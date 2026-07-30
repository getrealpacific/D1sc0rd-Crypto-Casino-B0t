"""
database/models.py — asyncpg connection pool + all database helpers.
Every public method is async and uses parameterised queries.
"""
from __future__ import annotations

import json
import logging
from decimal import Decimal
from pathlib import Path
from typing import Any

import asyncpg

logger = logging.getLogger("casino_bot.db")

_SCHEMA_PATH = Path(__file__).parent / "schema.sql"


class Database:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._pool: asyncpg.Pool | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────────
    async def connect(self) -> None:
        self._pool = await asyncpg.create_pool(
            self._dsn,
            min_size=2,
            max_size=10,
            command_timeout=30,
            init=self._init_connection,
        )
        logger.info("DB pool created.")

    @staticmethod
    async def _init_connection(conn: asyncpg.Connection) -> None:
        # Use Python Decimal for all NUMERIC columns
        await conn.set_type_codec(
            "numeric",
            encoder=str,
            decoder=Decimal,
            schema="pg_catalog",
            format="text",
        )

    async def create_tables(self) -> None:
        sql = _SCHEMA_PATH.read_text()
        async with self._pool.acquire() as conn:
            await conn.execute(sql)

    async def close(self) -> None:
        if self._pool:
            await self._pool.close()

    # ── convenience wrappers ──────────────────────────────────────────────────
    async def fetch(self, query: str, *args) -> list[asyncpg.Record]:
        async with self._pool.acquire() as conn:
            return await conn.fetch(query, *args)

    async def fetchrow(self, query: str, *args) -> asyncpg.Record | None:
        async with self._pool.acquire() as conn:
            return await conn.fetchrow(query, *args)

    async def fetchval(self, query: str, *args) -> Any:
        async with self._pool.acquire() as conn:
            return await conn.fetchval(query, *args)

    async def execute(self, query: str, *args) -> str:
        async with self._pool.acquire() as conn:
            return await conn.execute(query, *args)

    async def executemany(self, query: str, args: list) -> None:
        async with self._pool.acquire() as conn:
            await conn.executemany(query, args)

    def acquire(self):
        return self._pool.acquire()

    # =========================================================================
    # USERS
    # =========================================================================
    async def get_or_create_user(self, discord_id: int, username: str) -> asyncpg.Record:
        row = await self.fetchrow(
            "SELECT * FROM users WHERE discord_id = $1", discord_id
        )
        if row:
            # Update username if changed
            await self.execute(
                "UPDATE users SET username = $1 WHERE discord_id = $2",
                username, discord_id,
            )
            return row
        await self.execute(
            "INSERT INTO users (discord_id, username) VALUES ($1, $2) ON CONFLICT DO NOTHING",
            discord_id, username,
        )
        return await self.fetchrow("SELECT * FROM users WHERE discord_id = $1", discord_id)

    async def get_user(self, discord_id: int) -> asyncpg.Record | None:
        return await self.fetchrow("SELECT * FROM users WHERE discord_id = $1", discord_id)

    async def ban_user(self, discord_id: int, reason: str) -> None:
        await self.execute(
            "UPDATE users SET is_banned = TRUE, ban_reason = $1 WHERE discord_id = $2",
            reason, discord_id,
        )

    async def unban_user(self, discord_id: int) -> None:
        await self.execute(
            "UPDATE users SET is_banned = FALSE, ban_reason = NULL WHERE discord_id = $1",
            discord_id,
        )

    async def update_user_stats(
        self,
        discord_id: int,
        wagered: Decimal,
        won: Decimal,
        lost: Decimal,
        conn: asyncpg.Connection | None = None,
    ) -> None:
        sql = """
            UPDATE users
            SET total_wagered = total_wagered + $2,
                total_won     = total_won     + $3,
                total_lost    = total_lost    + $4
            WHERE discord_id = $1
        """
        if conn:
            await conn.execute(sql, discord_id, wagered, won, lost)
        else:
            await self.execute(sql, discord_id, wagered, won, lost)

    async def get_leaderboard(self, limit: int = 10) -> list[asyncpg.Record]:
        return await self.fetch(
            """SELECT discord_id, username, total_wagered, total_won, total_lost
               FROM users ORDER BY total_wagered DESC LIMIT $1""",
            limit,
        )

    # =========================================================================
    # BALANCES
    # =========================================================================
    async def get_balance(self, discord_id: int, currency: str) -> Decimal:
        val = await self.fetchval(
            "SELECT amount FROM balances WHERE discord_id = $1 AND currency = $2",
            discord_id, currency,
        )
        return val if val is not None else Decimal("0")

    async def get_all_balances(self, discord_id: int) -> dict[str, Decimal]:
        rows = await self.fetch(
            "SELECT currency, amount FROM balances WHERE discord_id = $1", discord_id
        )
        return {r["currency"]: r["amount"] for r in rows}

    async def ensure_balance_row(
        self, discord_id: int, currency: str, conn: asyncpg.Connection | None = None
    ) -> None:
        sql = """
            INSERT INTO balances (discord_id, currency, amount)
            VALUES ($1, $2, 0) ON CONFLICT DO NOTHING
        """
        if conn:
            await conn.execute(sql, discord_id, currency)
        else:
            await self.execute(sql, discord_id, currency)

    async def credit_balance(
        self,
        discord_id: int,
        currency: str,
        amount: Decimal,
        conn: asyncpg.Connection | None = None,
    ) -> None:
        sql = """
            INSERT INTO balances (discord_id, currency, amount) VALUES ($1, $2, $3)
            ON CONFLICT (discord_id, currency)
            DO UPDATE SET amount = balances.amount + EXCLUDED.amount
        """
        if conn:
            await conn.execute(sql, discord_id, currency, amount)
        else:
            await self.execute(sql, discord_id, currency, amount)

    async def debit_balance(
        self,
        discord_id: int,
        currency: str,
        amount: Decimal,
        conn: asyncpg.Connection | None = None,
    ) -> None:
        sql = """
            UPDATE balances SET amount = amount - $3
            WHERE discord_id = $1 AND currency = $2 AND amount >= $3
            RETURNING amount
        """
        if conn:
            result = await conn.fetchval(sql, discord_id, currency, amount)
        else:
            result = await self.fetchval(sql, discord_id, currency, amount)
        if result is None:
            raise ValueError(
                f"Insufficient balance for user {discord_id} ({currency}): "
                f"tried to debit {amount}"
            )

    # =========================================================================
    # DEPOSIT ADDRESSES
    # =========================================================================
    async def get_deposit_address(
        self, discord_id: int, currency: str
    ) -> asyncpg.Record | None:
        return await self.fetchrow(
            """SELECT * FROM deposit_addresses
               WHERE discord_id = $1 AND currency = $2 AND is_active = TRUE
               ORDER BY created_at DESC LIMIT 1""",
            discord_id, currency,
        )

    async def create_deposit_address(
        self,
        discord_id: int,
        currency: str,
        address: str,
        derivation_path: str | None = None,
    ) -> asyncpg.Record:
        return await self.fetchrow(
            """INSERT INTO deposit_addresses (discord_id, currency, address, derivation_path)
               VALUES ($1, $2, $3, $4) RETURNING *""",
            discord_id, currency, address, derivation_path,
        )

    async def get_all_active_deposit_addresses(
        self, currency: str
    ) -> list[asyncpg.Record]:
        return await self.fetch(
            "SELECT * FROM deposit_addresses WHERE currency = $1 AND is_active = TRUE",
            currency,
        )

    async def get_address_owner(self, address: str) -> asyncpg.Record | None:
        return await self.fetchrow(
            "SELECT * FROM deposit_addresses WHERE address = $1", address
        )

    # =========================================================================
    # DEPOSITS
    # =========================================================================
    async def create_deposit(
        self,
        discord_id: int,
        currency: str,
        amount: Decimal,
        txid: str,
        address: str,
    ) -> asyncpg.Record:
        return await self.fetchrow(
            """INSERT INTO deposits (discord_id, currency, amount, txid, address)
               VALUES ($1, $2, $3, $4, $5)
               ON CONFLICT (txid) DO UPDATE SET confirmations = deposits.confirmations
               RETURNING *""",
            discord_id, currency, amount, txid, address,
        )

    async def update_deposit_confirmations(self, txid: str, confirmations: int) -> None:
        await self.execute(
            "UPDATE deposits SET confirmations = $1 WHERE txid = $2",
            confirmations, txid,
        )

    async def mark_deposit_credited(self, txid: str) -> asyncpg.Record | None:
        return await self.fetchrow(
            """UPDATE deposits SET status = 'credited', credited_at = NOW()
               WHERE txid = $1 AND status != 'credited' RETURNING *""",
            txid,
        )

    async def get_pending_deposits(self) -> list[asyncpg.Record]:
        return await self.fetch(
            "SELECT * FROM deposits WHERE status IN ('pending', 'confirmed')"
        )

    async def get_user_deposits(
        self, discord_id: int, limit: int = 10
    ) -> list[asyncpg.Record]:
        return await self.fetch(
            "SELECT * FROM deposits WHERE discord_id = $1 ORDER BY created_at DESC LIMIT $2",
            discord_id, limit,
        )

    # =========================================================================
    # WITHDRAWALS
    # =========================================================================
    async def create_withdrawal(
        self,
        discord_id: int,
        currency: str,
        amount: Decimal,
        fee: Decimal,
        to_address: str,
    ) -> asyncpg.Record:
        return await self.fetchrow(
            """INSERT INTO withdrawals (discord_id, currency, amount, fee, to_address)
               VALUES ($1, $2, $3, $4, $5) RETURNING *""",
            discord_id, currency, amount, fee, to_address,
        )

    async def get_pending_withdrawals(self) -> list[asyncpg.Record]:
        return await self.fetch(
            "SELECT * FROM withdrawals WHERE status = 'pending' ORDER BY requested_at"
        )

    async def approve_withdrawal(
        self, withdrawal_id: int, admin_id: int, txid: str | None = None
    ) -> asyncpg.Record | None:
        return await self.fetchrow(
            """UPDATE withdrawals
               SET status = CASE WHEN $3::TEXT IS NOT NULL THEN 'sent' ELSE 'approved' END,
                   txid = $3, admin_id = $2, processed_at = NOW()
               WHERE id = $1 RETURNING *""",
            withdrawal_id, admin_id, txid,
        )

    async def cancel_withdrawal(
        self, withdrawal_id: int, discord_id: int
    ) -> asyncpg.Record | None:
        return await self.fetchrow(
            """UPDATE withdrawals SET status = 'cancelled', processed_at = NOW()
               WHERE id = $1 AND discord_id = $2 AND status = 'pending' RETURNING *""",
            withdrawal_id, discord_id,
        )

    async def get_user_withdrawals(
        self, discord_id: int, limit: int = 10
    ) -> list[asyncpg.Record]:
        return await self.fetch(
            """SELECT * FROM withdrawals WHERE discord_id = $1
               ORDER BY requested_at DESC LIMIT $2""",
            discord_id, limit,
        )

    # =========================================================================
    # BETS
    # =========================================================================
    async def record_bet(
        self,
        discord_id: int,
        game: str,
        currency: str,
        bet_amount: Decimal,
        payout_amount: Decimal,
        result: str,
        details: dict,
        server_seed: str,
        client_seed: str,
        nonce: int,
        seed_hash: str,
        conn: asyncpg.Connection | None = None,
    ) -> asyncpg.Record:
        profit = payout_amount - bet_amount
        sql = """
            INSERT INTO bets
                (discord_id, game, currency, bet_amount, payout_amount, profit,
                 result, details, server_seed, client_seed, nonce, hash)
            VALUES ($1,$2,$3,$4,$5,$6,$7,$8::jsonb,$9,$10,$11,$12)
            RETURNING *
        """
        args = (
            discord_id, game, currency, bet_amount, payout_amount, profit,
            result, json.dumps(details), server_seed, client_seed, nonce, seed_hash,
        )
        if conn:
            return await conn.fetchrow(sql, *args)
        return await self.fetchrow(sql, *args)

    async def get_user_bets(
        self, discord_id: int, limit: int = 20, game: str | None = None
    ) -> list[asyncpg.Record]:
        if game:
            return await self.fetch(
                """SELECT * FROM bets WHERE discord_id = $1 AND game = $2
                   ORDER BY created_at DESC LIMIT $3""",
                discord_id, game, limit,
            )
        return await self.fetch(
            "SELECT * FROM bets WHERE discord_id = $1 ORDER BY created_at DESC LIMIT $2",
            discord_id, limit,
        )

    async def get_bet_by_id(self, bet_id: int) -> asyncpg.Record | None:
        return await self.fetchrow("SELECT * FROM bets WHERE id = $1", bet_id)

    # =========================================================================
    # HOUSE WALLETS
    # =========================================================================
    async def get_house_wallet(
        self, wallet_type: str, currency: str
    ) -> asyncpg.Record | None:
        return await self.fetchrow(
            "SELECT * FROM house_wallets WHERE wallet_type = $1 AND currency = $2",
            wallet_type, currency,
        )

    async def credit_house_wallet(
        self,
        wallet_type: str,
        currency: str,
        amount: Decimal,
        conn: asyncpg.Connection | None = None,
    ) -> None:
        sql = """
            UPDATE house_wallets SET balance = balance + $3
            WHERE wallet_type = $1 AND currency = $2
        """
        if conn:
            await conn.execute(sql, wallet_type, currency, amount)
        else:
            await self.execute(sql, wallet_type, currency, amount)

    async def debit_house_wallet(
        self,
        wallet_type: str,
        currency: str,
        amount: Decimal,
        conn: asyncpg.Connection | None = None,
    ) -> None:
        sql = """
            UPDATE house_wallets SET balance = balance - $3
            WHERE wallet_type = $1 AND currency = $2 AND balance >= $3
            RETURNING balance
        """
        if conn:
            result = await conn.fetchval(sql, wallet_type, currency, amount)
        else:
            result = await self.fetchval(sql, wallet_type, currency, amount)
        if result is None:
            raise ValueError(f"House wallet {wallet_type}/{currency} has insufficient funds.")

    async def set_house_wallet_address(
        self, wallet_type: str, currency: str, address: str
    ) -> None:
        await self.execute(
            """UPDATE house_wallets SET address = $3
               WHERE wallet_type = $1 AND currency = $2""",
            wallet_type, currency, address,
        )

    async def get_all_house_wallets(self) -> list[asyncpg.Record]:
        return await self.fetch("SELECT * FROM house_wallets ORDER BY currency, wallet_type")

    # =========================================================================
    # HOUSE LEDGER
    # =========================================================================
    async def add_ledger_entry(
        self,
        event_type: str,
        currency: str,
        amount: Decimal,
        from_wallet: str | None = None,
        to_wallet: str | None = None,
        reference_id: int | None = None,
        notes: str | None = None,
        conn: asyncpg.Connection | None = None,
    ) -> None:
        sql = """
            INSERT INTO house_ledger
                (event_type, currency, amount, from_wallet, to_wallet, reference_id, notes)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
        """
        args = (event_type, currency, amount, from_wallet, to_wallet, reference_id, notes)
        if conn:
            await conn.execute(sql, *args)
        else:
            await self.execute(sql, *args)

    async def get_house_summary(self, currency: str) -> dict[str, Any]:
        rows = await self.fetch(
            """SELECT wallet_type, balance, address
               FROM house_wallets WHERE currency = $1""",
            currency,
        )
        return {r["wallet_type"]: {"balance": r["balance"], "address": r["address"]} for r in rows}

    # =========================================================================
    # PROVABLY FAIR SEEDS
    # =========================================================================
    async def get_active_seed(self, discord_id: int) -> asyncpg.Record | None:
        return await self.fetchrow(
            """SELECT * FROM fair_seeds
               WHERE discord_id = $1 AND is_active = TRUE
               ORDER BY created_at DESC LIMIT 1""",
            discord_id,
        )

    async def create_seed(
        self,
        discord_id: int,
        server_seed: str,
        server_seed_hash: str,
        client_seed: str | None = None,
    ) -> asyncpg.Record:
        if client_seed:
            return await self.fetchrow(
                """INSERT INTO fair_seeds (discord_id, server_seed, server_seed_hash, client_seed)
                   VALUES ($1,$2,$3,$4) RETURNING *""",
                discord_id, server_seed, server_seed_hash, client_seed,
            )
        return await self.fetchrow(
            """INSERT INTO fair_seeds (discord_id, server_seed, server_seed_hash)
               VALUES ($1,$2,$3) RETURNING *""",
            discord_id, server_seed, server_seed_hash,
        )

    async def increment_nonce(self, discord_id: int) -> int:
        return await self.fetchval(
            """UPDATE fair_seeds SET nonce = nonce + 1
               WHERE discord_id = $1 AND is_active = TRUE
               RETURNING nonce""",
            discord_id,
        )

    async def rotate_seeds(
        self,
        discord_id: int,
        new_server_seed: str,
        new_server_seed_hash: str,
    ) -> asyncpg.Record:
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """UPDATE fair_seeds SET is_active = FALSE, rotated_at = NOW()
                       WHERE discord_id = $1 AND is_active = TRUE""",
                    discord_id,
                )
                return await conn.fetchrow(
                    """INSERT INTO fair_seeds (discord_id, server_seed, server_seed_hash)
                       VALUES ($1,$2,$3) RETURNING *""",
                    discord_id, new_server_seed, new_server_seed_hash,
                )

    async def update_client_seed(self, discord_id: int, client_seed: str) -> None:
        await self.execute(
            """UPDATE fair_seeds SET client_seed = $2
               WHERE discord_id = $1 AND is_active = TRUE""",
            discord_id, client_seed,
        )

    # =========================================================================
    # REFERRALS
    # =========================================================================
    async def get_referral_code(self, discord_id: int) -> str | None:
        return await self.fetchval(
            "SELECT referral_code FROM users WHERE discord_id = $1", discord_id
        )

    async def get_user_by_referral_code(self, code: str) -> asyncpg.Record | None:
        return await self.fetchrow(
            "SELECT * FROM users WHERE referral_code = $1", code
        )

    async def set_referrer(self, discord_id: int, referrer_id: int) -> bool:
        """Returns True if referrer was set, False if already has one."""
        result = await self.fetchval(
            """UPDATE users SET referrer_id = $2
               WHERE discord_id = $1 AND referrer_id IS NULL RETURNING discord_id""",
            discord_id, referrer_id,
        )
        return result is not None

    async def create_referral_record(
        self,
        referrer_id: int,
        referred_id: int,
        currency: str,
        bonus_amount: Decimal,
    ) -> None:
        await self.execute(
            """INSERT INTO referrals (referrer_id, referred_id, currency, bonus_amount)
               VALUES ($1,$2,$3,$4) ON CONFLICT (referred_id) DO NOTHING""",
            referrer_id, referred_id, currency, bonus_amount,
        )

    async def get_referral_stats(self, discord_id: int) -> list[asyncpg.Record]:
        return await self.fetch(
            """SELECT r.*, u.username FROM referrals r
               JOIN users u ON u.discord_id = r.referred_id
               WHERE r.referrer_id = $1""",
            discord_id,
        )

    # =========================================================================
    # AUDIT LOG
    # =========================================================================
    async def audit(
        self,
        action: str,
        actor_id: int | None = None,
        target_id: int | None = None,
        details: dict | None = None,
    ) -> None:
        await self.execute(
            """INSERT INTO audit_log (actor_id, action, target_id, details)
               VALUES ($1,$2,$3,$4::jsonb)""",
            actor_id, action, target_id,
            json.dumps(details) if details else None,
        )

    async def get_audit_logs(
        self, limit: int = 50, actor_id: int | None = None
    ) -> list[asyncpg.Record]:
        if actor_id:
            return await self.fetch(
                """SELECT * FROM audit_log WHERE actor_id = $1
                   ORDER BY created_at DESC LIMIT $2""",
                actor_id, limit,
            )
        return await self.fetch(
            "SELECT * FROM audit_log ORDER BY created_at DESC LIMIT $1", limit
        )

    # =========================================================================
    # BOT CONFIG
    # =========================================================================
    async def get_config(self, key: str, default: str | None = None) -> str | None:
        val = await self.fetchval("SELECT value FROM bot_config WHERE key = $1", key)
        return val if val is not None else default

    async def set_config(self, key: str, value: str, updated_by: int | None = None) -> None:
        await self.execute(
            """INSERT INTO bot_config (key, value, updated_by, updated_at)
               VALUES ($1,$2,$3,NOW())
               ON CONFLICT (key) DO UPDATE
               SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by,
                   updated_at = NOW()""",
            key, value, updated_by,
        )
