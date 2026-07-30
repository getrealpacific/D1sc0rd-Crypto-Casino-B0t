"""
services/crypto_service.py
Background monitor: polls blockchain APIs for new deposits
and credits them to user balances.
"""
from __future__ import annotations

import asyncio
import logging
from decimal import Decimal

from config import Config
from database.models import Database
from services.wallet_service import WalletService
from utils.security import double_spend_guard

logger = logging.getLogger("casino_bot.crypto_monitor")


class CryptoMonitorService:
    def __init__(self, db: Database, wallet_service: WalletService) -> None:
        self.db = db
        self.wallet_service = wallet_service
        self._running = False
        self._task: asyncio.Task | None = None

    async def start_monitoring(self) -> None:
        self._running = True
        logger.info("Crypto deposit monitor started (interval=%ds).", Config.MONITOR_INTERVAL)
        while self._running:
            try:
                await self._scan_all_currencies()
            except Exception as exc:
                logger.error("Monitor scan error: %s", exc, exc_info=True)
            await asyncio.sleep(Config.MONITOR_INTERVAL)

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()

    async def _scan_all_currencies(self) -> None:
        for currency in Config.SUPPORTED_COINS:
            await self._scan_currency(currency)

    async def _scan_currency(self, currency: str) -> None:
        try:
            wallet = self.wallet_service.get_wallet(currency)
        except ValueError:
            return

        active_addresses = await self.db.get_all_active_deposit_addresses(currency)
        if not active_addresses:
            return

        confirm_req = {
            "BTC": Config.BTC_CONFIRMATIONS,
            "LTC": Config.LTC_CONFIRMATIONS,
            "SOL": Config.SOL_CONFIRMATIONS,
        }.get(currency, 1)

        for addr_row in active_addresses:
            address = addr_row["address"]
            discord_id = addr_row["discord_id"]

            try:
                txs = await wallet.get_transactions(address)
            except Exception as exc:
                logger.warning("Failed to fetch TXs for %s/%s: %s", currency, address, exc)
                continue

            for tx in txs:
                txid = tx.get("txid", "")
                amount: Decimal = tx.get("amount", Decimal("0"))
                confirmations: int = tx.get("confirmations", 0)

                if not txid or amount <= 0:
                    continue
                if confirmations < confirm_req:
                    # Update confirmation count only
                    await self.db.update_deposit_confirmations(txid, confirmations)
                    continue

                # Double-spend guard (fast in-memory path)
                is_new = await double_spend_guard.check_and_register(txid)
                if not is_new:
                    continue

                credited = await self.wallet_service.credit_confirmed_deposit(
                    discord_id=discord_id,
                    currency=currency,
                    amount=amount,
                    txid=txid,
                    address=address,
                )
                if credited:
                    logger.info(
                        "Deposit credited: user=%d currency=%s amount=%s txid=%s",
                        discord_id, currency, amount, txid,
                    )
