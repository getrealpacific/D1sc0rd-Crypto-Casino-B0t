"""
services/house_wallet.py
House Wallet Manager — central accounting layer.

Wallet types:
  profit   — accumulated casino profit
  reserve  — operational reserve
  payout   — funds allocated for paying winners
  loss     — mirror ledger of player losses (for audit)

When a player LOSES a bet:
  1. bet_amount credited to house 'loss' wallet  (ledger only)
  2. bet_amount credited to house 'profit' wallet

When a player WINS a bet:
  1. payout_amount debited from house 'payout' wallet
  2. payout_amount credited to player balance
"""
from __future__ import annotations

import logging
from decimal import Decimal

import asyncpg

from database.models import Database

logger = logging.getLogger("casino_bot.house_wallet")


class HouseWalletManager:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ── Bet settlement ────────────────────────────────────────────────────────
    async def settle_loss(
        self,
        discord_id: int,
        currency: str,
        amount: Decimal,
        bet_id: int,
        conn: asyncpg.Connection,
    ) -> None:
        """
        Player lost `amount`. Transfer it into the house ledger.
        The player balance was already debited before calling this.
        """
        # Credit loss wallet (mirror of player loss for audit)
        await self.db.credit_house_wallet("loss", currency, amount, conn)
        # Credit profit wallet (actual house gain)
        await self.db.credit_house_wallet("profit", currency, amount, conn)
        # Ledger entry
        await self.db.add_ledger_entry(
            event_type="bet_loss",
            currency=currency,
            amount=amount,
            from_wallet=f"user:{discord_id}",
            to_wallet="house:profit",
            reference_id=bet_id,
            notes=f"Player {discord_id} lost bet #{bet_id}",
            conn=conn,
        )
        logger.info(
            "Settled loss: user=%d currency=%s amount=%s bet=%d",
            discord_id, currency, amount, bet_id,
        )

    async def settle_win(
        self,
        discord_id: int,
        currency: str,
        payout: Decimal,
        profit: Decimal,
        bet_id: int,
        conn: asyncpg.Connection,
    ) -> None:
        """
        Player won `payout` (their original bet + winnings).
        `profit` = payout - original_bet (net gain to player, net loss to house).
        Debit payout from house payout wallet.
        The player balance is credited by the calling game cog.
        """
        try:
            await self.db.debit_house_wallet("payout", currency, payout, conn)
        except ValueError:
            # Payout wallet empty — pull from profit wallet as fallback
            logger.warning(
                "Payout wallet empty for %s, drawing from profit wallet.", currency
            )
            await self.db.debit_house_wallet("profit", currency, payout, conn)

        await self.db.add_ledger_entry(
            event_type="bet_win",
            currency=currency,
            amount=payout,
            from_wallet="house:payout",
            to_wallet=f"user:{discord_id}",
            reference_id=bet_id,
            notes=f"Player {discord_id} won bet #{bet_id}",
            conn=conn,
        )
        logger.info(
            "Settled win: user=%d currency=%s payout=%s bet=%d",
            discord_id, currency, payout, bet_id,
        )

    # ── Deposit accounting ─────────────────────────────────────────────────────
    async def on_deposit(
        self,
        discord_id: int,
        currency: str,
        amount: Decimal,
        deposit_id: int,
    ) -> None:
        """
        When a deposit is confirmed, add a portion to the payout reserve
        so there are always funds to pay winners.
        """
        # Move 80% of deposit into payout wallet, keep 20% in reserve
        payout_share = (amount * Decimal("0.80")).quantize(Decimal("1e-8"))
        reserve_share = amount - payout_share

        await self.db.credit_house_wallet("payout", currency, payout_share)
        await self.db.credit_house_wallet("reserve", currency, reserve_share)
        await self.db.add_ledger_entry(
            event_type="deposit",
            currency=currency,
            amount=amount,
            from_wallet=f"user:{discord_id}",
            to_wallet="house:payout+reserve",
            reference_id=deposit_id,
            notes=f"Deposit from user {discord_id}",
        )

    # ── Withdrawal accounting ──────────────────────────────────────────────────
    async def on_withdrawal(
        self,
        discord_id: int,
        currency: str,
        amount: Decimal,
        withdrawal_id: int,
    ) -> None:
        """
        Deduct from payout wallet when a withdrawal is processed.
        """
        try:
            await self.db.debit_house_wallet("payout", currency, amount)
        except ValueError:
            await self.db.debit_house_wallet("reserve", currency, amount)
        await self.db.add_ledger_entry(
            event_type="withdrawal",
            currency=currency,
            amount=amount,
            from_wallet="house:payout",
            to_wallet=f"user:{discord_id}",
            reference_id=withdrawal_id,
            notes=f"Withdrawal by user {discord_id}",
        )

    # ── Referral bonus ────────────────────────────────────────────────────────
    async def on_referral_bonus(
        self,
        referrer_id: int,
        referred_id: int,
        currency: str,
        amount: Decimal,
    ) -> None:
        await self.db.debit_house_wallet("profit", currency, amount)
        await self.db.add_ledger_entry(
            event_type="referral",
            currency=currency,
            amount=amount,
            from_wallet="house:profit",
            to_wallet=f"user:{referrer_id}",
            notes=f"Referral bonus for referring user {referred_id}",
        )

    # ── Balance replenishment ─────────────────────────────────────────────────
    async def top_up_payout_from_profit(self, currency: str) -> None:
        """
        Admin helper: move half of profit wallet balance into payout wallet
        to ensure sufficient liquidity for payouts.
        """
        profit_row = await self.db.get_house_wallet("profit", currency)
        if not profit_row:
            return
        move = (profit_row["balance"] / 2).quantize(Decimal("1e-8"))
        if move <= 0:
            return
        await self.db.debit_house_wallet("profit", currency, move)
        await self.db.credit_house_wallet("payout", currency, move)
        await self.db.add_ledger_entry(
            event_type="internal_transfer",
            currency=currency,
            amount=move,
            from_wallet="house:profit",
            to_wallet="house:payout",
            notes="Auto top-up payout from profit",
        )
        logger.info("Topped up %s payout wallet by %s from profit.", currency, move)

    # ── Statistics ────────────────────────────────────────────────────────────
    async def get_stats(self, currency: str) -> dict:
        summary = await self.db.get_house_summary(currency)
        total_bets = await self.db.fetchval(
            "SELECT COALESCE(SUM(bet_amount), 0) FROM bets WHERE currency = $1", currency
        )
        total_payouts = await self.db.fetchval(
            "SELECT COALESCE(SUM(payout_amount), 0) FROM bets WHERE currency = $1", currency
        )
        return {
            "wallets": summary,
            "total_bets_volume": total_bets or Decimal("0"),
            "total_payouts": total_payouts or Decimal("0"),
            "net_profit": (total_bets or Decimal("0")) - (total_payouts or Decimal("0")),
        }
