"""
utils/security.py
Rate limiting, anti-abuse, and security helpers.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import defaultdict
from decimal import Decimal
from functools import wraps
from typing import Callable

import discord
from discord import app_commands

logger = logging.getLogger("casino_bot.security")


# ── In-memory rate limiter ────────────────────────────────────────────────────
class RateLimiter:
    """Sliding-window rate limiter keyed by (user_id, action)."""

    def __init__(self) -> None:
        # {(user_id, action): [timestamp, ...]}
        self._buckets: dict[tuple, list[float]] = defaultdict(list)
        self._lock = asyncio.Lock()

    async def check(
        self,
        user_id: int,
        action: str,
        max_calls: int,
        window_seconds: float,
    ) -> bool:
        """
        Returns True if allowed, False if rate-limited.
        Removes stale timestamps automatically.
        """
        async with self._lock:
            key = (user_id, action)
            now = time.monotonic()
            bucket = self._buckets[key]
            # Remove timestamps outside the window
            self._buckets[key] = [t for t in bucket if now - t < window_seconds]
            if len(self._buckets[key]) >= max_calls:
                return False
            self._buckets[key].append(now)
            return True

    async def remaining_wait(
        self,
        user_id: int,
        action: str,
        max_calls: int,
        window_seconds: float,
    ) -> float:
        async with self._lock:
            key = (user_id, action)
            now = time.monotonic()
            bucket = [t for t in self._buckets.get(key, []) if now - t < window_seconds]
            if len(bucket) < max_calls:
                return 0.0
            oldest = min(bucket)
            return window_seconds - (now - oldest)


# Singleton rate limiter instance shared across the bot
rate_limiter = RateLimiter()


# ── Discord cooldown decorator ────────────────────────────────────────────────
def game_cooldown(seconds: float = 3.0, max_calls: int = 1):
    """
    Decorator for slash command callbacks. Enforces a per-user cooldown
    using the in-memory rate limiter.
    """
    def decorator(func: Callable):
        @wraps(func)
        async def wrapper(self, interaction: discord.Interaction, *args, **kwargs):
            allowed = await rate_limiter.check(
                interaction.user.id, func.__name__, max_calls, seconds
            )
            if not allowed:
                wait = await rate_limiter.remaining_wait(
                    interaction.user.id, func.__name__, max_calls, seconds
                )
                await interaction.response.send_message(
                    f"⏱️ Please wait **{wait:.1f}s** before using this command again.",
                    ephemeral=True,
                )
                return
            return await func(self, interaction, *args, **kwargs)
        return wrapper
    return decorator


# ── Bet validation ────────────────────────────────────────────────────────────
def validate_bet(
    amount: Decimal,
    balance: Decimal,
    min_bet: Decimal,
    max_bet: Decimal,
) -> str | None:
    """
    Validate a bet amount. Returns an error string or None if valid.
    """
    if amount <= Decimal("0"):
        return "Bet amount must be greater than 0."
    if amount < min_bet:
        return f"Minimum bet is **{min_bet}**."
    if amount > max_bet:
        return f"Maximum bet is **{max_bet}**."
    if amount > balance:
        return f"Insufficient balance. You have **{balance:.8f}**."
    return None


# ── Address validation ────────────────────────────────────────────────────────
def validate_address(address: str, currency: str) -> bool:
    """
    Basic sanity-check for crypto addresses.
    Not a full validation — real validation done by the wallet layer.
    """
    currency = currency.upper()
    if not address or len(address) < 20:
        return False
    if currency == "BTC":
        # P2PKH (1...), P2SH (3...), bech32 (bc1...)
        return address[0] in ("1", "3") or address.startswith("bc1")
    if currency == "LTC":
        return address[0] in ("L", "M") or address.startswith("ltc1")
    if currency == "SOL":
        # Base58 44-char
        return 32 <= len(address) <= 44
    return False


# ── Double-spend guard ────────────────────────────────────────────────────────
class DoubleSpendGuard:
    """
    Prevents processing the same txid twice within a session.
    The database UNIQUE constraint on deposits.txid is the authoritative guard;
    this is an in-memory fast-path check.
    """
    def __init__(self) -> None:
        self._seen: set[str] = set()
        self._lock = asyncio.Lock()

    async def check_and_register(self, txid: str) -> bool:
        """Returns True if txid is new (not seen before)."""
        async with self._lock:
            if txid in self._seen:
                return False
            self._seen.add(txid)
            return True


double_spend_guard = DoubleSpendGuard()


# ── IP / identifier hashing ───────────────────────────────────────────────────
def hash_identifier(value: str) -> str:
    """One-way hash of an identifier for audit logs (no PII stored raw)."""
    return hashlib.sha256(value.encode()).hexdigest()[:16]


# ── Ban check helper ──────────────────────────────────────────────────────────
async def is_banned(db, discord_id: int) -> bool:
    user = await db.get_user(discord_id)
    return bool(user and user["is_banned"])


# ── Admin check ───────────────────────────────────────────────────────────────
def is_admin(interaction: discord.Interaction, admin_role_id: int | None) -> bool:
    if not admin_role_id:
        return interaction.user.guild_permissions.administrator
    return any(r.id == admin_role_id for r in getattr(interaction.user, "roles", []))
