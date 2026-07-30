"""
config.py — Central configuration loaded from environment variables.
All settings are typed and validated at import time.
"""
import os
from decimal import Decimal


def _require(key: str) -> str:
    val = os.getenv(key)
    if not val:
        raise EnvironmentError(f"Required environment variable '{key}' is not set.")
    return val


def _optional(key: str, default: str = "") -> str:
    return os.getenv(key, default)


class Config:
    # ── Discord ───────────────────────────────────────────────────────────────
    DISCORD_TOKEN: str = _require("DISCORD_TOKEN")
    APPLICATION_ID: int = int(_require("APPLICATION_ID"))
    GUILD_ID: int | None = int(os.getenv("GUILD_ID")) if os.getenv("GUILD_ID") else None
    ADMIN_ROLE_ID: int | None = int(os.getenv("ADMIN_ROLE_ID")) if os.getenv("ADMIN_ROLE_ID") else None
    LOG_CHANNEL_ID: int | None = int(os.getenv("LOG_CHANNEL_ID")) if os.getenv("LOG_CHANNEL_ID") else None

    # ── Database ──────────────────────────────────────────────────────────────
    DATABASE_URL: str = _require("DATABASE_URL")

    # ── Crypto API keys ───────────────────────────────────────────────────────
    BLOCKCYPHER_TOKEN: str = _optional("BLOCKCYPHER_TOKEN")
    SOLANA_RPC_URL: str = _optional("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")

    # ── House wallet addresses (admin-configurable via /admin walletset) ───────
    BTC_HOUSE_WALLET: str = _optional("BTC_HOUSE_WALLET")
    LTC_HOUSE_WALLET: str = _optional("LTC_HOUSE_WALLET")
    SOL_HOUSE_WALLET: str = _optional("SOL_HOUSE_WALLET")

    # ── Minimum bet / withdrawal limits ───────────────────────────────────────
    MIN_BET: Decimal = Decimal(_optional("MIN_BET", "0.00001"))
    MAX_BET: Decimal = Decimal(_optional("MAX_BET", "1.0"))
    MIN_WITHDRAWAL: Decimal = Decimal(_optional("MIN_WITHDRAWAL", "0.0001"))

    # ── House edge (e.g. 0.02 = 2%) ───────────────────────────────────────────
    HOUSE_EDGE: Decimal = Decimal(_optional("HOUSE_EDGE", "0.02"))

    # ── Confirmations required before crediting deposits ──────────────────────
    BTC_CONFIRMATIONS: int = int(_optional("BTC_CONFIRMATIONS", "1"))
    LTC_CONFIRMATIONS: int = int(_optional("LTC_CONFIRMATIONS", "1"))
    SOL_CONFIRMATIONS: int = int(_optional("SOL_CONFIRMATIONS", "1"))

    # ── Referral system ───────────────────────────────────────────────────────
    REFERRAL_BONUS_PERCENT: Decimal = Decimal(_optional("REFERRAL_BONUS_PERCENT", "5"))

    # ── Rate limiting / anti-abuse ────────────────────────────────────────────
    GLOBAL_COOLDOWN_SECONDS: int = int(_optional("GLOBAL_COOLDOWN_SECONDS", "3"))
    WITHDRAWAL_COOLDOWN_SECONDS: int = int(_optional("WITHDRAWAL_COOLDOWN_SECONDS", "60"))

    # ── HD Wallet seed (KEEP SECRET) ──────────────────────────────────────────
    HD_WALLET_MNEMONIC: str = _optional("HD_WALLET_MNEMONIC")

    # ── Supported currencies (symbol → display) ───────────────────────────────
    SUPPORTED_COINS: dict[str, str] = {
        "BTC": "Bitcoin",
        "LTC": "Litecoin",
        "SOL": "Solana",
    }

    # ── Monitoring interval (seconds) ─────────────────────────────────────────
    MONITOR_INTERVAL: int = int(_optional("MONITOR_INTERVAL", "60"))

    # ── Deposit address expiry (seconds, 0 = never) ───────────────────────────
    DEPOSIT_EXPIRY: int = int(_optional("DEPOSIT_EXPIRY", "0"))

    # ── Withdrawal auto-approve threshold ─────────────────────────────────────
    AUTO_APPROVE_THRESHOLD: Decimal = Decimal(_optional("AUTO_APPROVE_THRESHOLD", "0.01"))
