"""
services/wallet_service.py
User-facing wallet operations: address generation, deposit crediting,
withdrawal queue management.
"""
from __future__ import annotations

import logging
import os
from decimal import Decimal

from config import Config
from database.models import Database
from services.house_wallet import HouseWalletManager
from utils import validate_address, generate_server_seed, hash_server_seed
from wallets import BTCWallet, LTCWallet, SOLWallet, BaseWallet

logger = logging.getLogger("casino_bot.wallet_service")


class WalletService:
    def __init__(self, db: Database, house_wallet: HouseWalletManager) -> None:
        self.db = db
        self.house_wallet = house_wallet
        seed = os.getenv("HD_WALLET_MNEMONIC") or os.getenv("HD_WALLET_SEED_HEX")
        self._wallets: dict[str, BaseWallet] = {
            "BTC": BTCWallet(seed, Config.BLOCKCYPHER_TOKEN),
            "LTC": LTCWallet(seed, Config.BLOCKCYPHER_TOKEN),
            "SOL": SOLWallet(seed, Config.SOLANA_RPC_URL),
        }

    def get_wallet(self, currency: str) -> BaseWallet:
        w = self._wallets.get(currency.upper())
        if not w:
            raise ValueError(f"Unsupported currency: {currency}")
        return w

    # ── User initialisation ───────────────────────────────────────────────────
    async def ensure_user(self, discord_id: int, username: str) -> None:
        """Ensure user row and provably-fair seed exist."""
        await self.db.get_or_create_user(discord_id, username)
        seed_row = await self.db.get_active_seed(discord_id)
        if not seed_row:
            ss = generate_server_seed()
            await self.db.create_seed(discord_id, ss, hash_server_seed(ss))

    # ── Deposit addresses ──────────────────────────────────────────────────────
    async def get_or_create_deposit_address(
        self, discord_id: int, currency: str
    ) -> str:
        currency = currency.upper()
        existing = await self.db.get_deposit_address(discord_id, currency)
        if existing:
            return existing["address"]

        # Count existing addresses for this user to derive next index
        rows = await self.db.fetch(
            "SELECT COUNT(*) AS cnt FROM deposit_addresses WHERE discord_id=$1 AND currency=$2",
            discord_id, currency,
        )
        index = rows[0]["cnt"] if rows else 0

        wallet = self.get_wallet(currency)
        info = wallet.generate_deposit_address(discord_id, index)
        await self.db.create_deposit_address(
            discord_id, currency, info.address, info.derivation_path
        )
        logger.info(
            "Generated %s deposit address for user %d: %s",
            currency, discord_id, info.address,
        )
        return info.address

    # ── Deposit crediting ──────────────────────────────────────────────────────
    async def credit_confirmed_deposit(
        self,
        discord_id: int,
        currency: str,
        amount: Decimal,
        txid: str,
        address: str,
    ) -> bool:
        """
        Credit a confirmed on-chain deposit to the user's balance.
        Returns True if credited successfully, False if already processed.
        """
        async with self.db.acquire() as conn:
            async with conn.transaction():
                dep = await conn.fetchrow(
                    "SELECT * FROM deposits WHERE txid = $1", txid
                )
                if dep and dep["status"] == "credited":
                    return False  # Already credited

                # Insert or update deposit record
                await conn.execute(
                    """INSERT INTO deposits (discord_id, currency, amount, txid, address, status)
                       VALUES ($1,$2,$3,$4,$5,'confirmed')
                       ON CONFLICT (txid) DO UPDATE
                       SET confirmations = deposits.confirmations + 1, status = 'confirmed'""",
                    discord_id, currency, amount, txid, address,
                )

                # Credit user balance
                await self.db.credit_balance(discord_id, currency, amount, conn)

                # Mark credited
                dep = await conn.fetchrow(
                    """UPDATE deposits SET status='credited', credited_at=NOW()
                       WHERE txid=$1 RETURNING id""",
                    txid,
                )
                dep_id = dep["id"] if dep else 0

                # Update user stats
                await self.db.execute(
                    "UPDATE users SET total_deposited = total_deposited + $2 WHERE discord_id = $1",
                    discord_id, amount,
                )

        # House wallet accounting (outside transaction for isolation)
        await self.house_wallet.on_deposit(discord_id, currency, amount, dep_id)
        await self.db.audit(
            "deposit_credited",
            actor_id=None,
            target_id=discord_id,
            details={"txid": txid, "currency": currency, "amount": str(amount)},
        )
        logger.info(
            "Credited %s %s deposit to user %d (txid=%s)",
            amount, currency, discord_id, txid,
        )
        return True

    # ── Withdrawals ────────────────────────────────────────────────────────────
    async def request_withdrawal(
        self,
        discord_id: int,
        currency: str,
        amount: Decimal,
        to_address: str,
    ) -> dict:
        currency = currency.upper()
        wallet = self.get_wallet(currency)

        # Validate address
        if not wallet.validate_address(to_address):
            return {"ok": False, "error": "Invalid withdrawal address."}

        # Check minimums
        if amount < Config.MIN_WITHDRAWAL:
            return {
                "ok": False,
                "error": f"Minimum withdrawal is {Config.MIN_WITHDRAWAL} {currency}.",
            }

        # Estimate fee (fixed for now; integrate fee estimation APIs in production)
        fee = Decimal("0.0001") if currency in ("BTC", "LTC") else Decimal("0.000005")
        net_amount = amount - fee

        if net_amount <= 0:
            return {"ok": False, "error": "Amount too small to cover network fee."}

        async with self.db.acquire() as conn:
            async with conn.transaction():
                # Debit balance
                try:
                    await self.db.debit_balance(discord_id, currency, amount, conn)
                except ValueError:
                    return {"ok": False, "error": "Insufficient balance."}

                # Create withdrawal record
                wd = await self.db.create_withdrawal(
                    discord_id, currency, net_amount, fee, to_address
                )

        await self.db.audit(
            "withdrawal_requested",
            actor_id=discord_id,
            target_id=discord_id,
            details={
                "currency": currency,
                "amount": str(amount),
                "net_amount": str(net_amount),
                "to_address": to_address,
            },
        )
        return {"ok": True, "withdrawal": dict(wd), "fee": fee, "net": net_amount}

    async def approve_withdrawal(
        self, withdrawal_id: int, admin_id: int
    ) -> dict:
        """
        Admin approves a withdrawal. In production this triggers the on-chain send.
        """
        wd = await self.db.fetchrow(
            "SELECT * FROM withdrawals WHERE id=$1", withdrawal_id
        )
        if not wd:
            return {"ok": False, "error": "Withdrawal not found."}
        if wd["status"] not in ("pending",):
            return {"ok": False, "error": f"Withdrawal is already {wd['status']}."}

        # TODO: in production, call wallet.send() here and capture the txid
        txid = None  # Replace with actual txid from blockchain broadcast

        updated = await self.db.approve_withdrawal(withdrawal_id, admin_id, txid)

        await self.house_wallet.on_withdrawal(
            wd["discord_id"], wd["currency"], wd["amount"], withdrawal_id
        )
        await self.db.audit(
            "withdrawal_approved",
            actor_id=admin_id,
            target_id=wd["discord_id"],
            details={"withdrawal_id": withdrawal_id, "txid": txid},
        )
        return {"ok": True, "withdrawal": dict(updated)}

    async def cancel_withdrawal(
        self, withdrawal_id: int, discord_id: int
    ) -> dict:
        """User cancels their own pending withdrawal; balance is refunded."""
        wd = await self.db.fetchrow(
            "SELECT * FROM withdrawals WHERE id=$1 AND discord_id=$2",
            withdrawal_id, discord_id,
        )
        if not wd:
            return {"ok": False, "error": "Withdrawal not found."}
        if wd["status"] != "pending":
            return {"ok": False, "error": "Only pending withdrawals can be cancelled."}

        async with self.db.acquire() as conn:
            async with conn.transaction():
                await self.db.cancel_withdrawal(withdrawal_id, discord_id)
                # Refund: amount + fee
                refund = wd["amount"] + wd["fee"]
                await self.db.credit_balance(discord_id, wd["currency"], refund, conn)

        return {"ok": True}
