"""
utils/provably_fair.py
Provably fair gambling engine.

Every outcome is derived from:
    HMAC-SHA256(server_seed, client_seed:nonce)

The server_seed_hash is revealed to the user BEFORE play. After play the
raw server_seed is revealed so the user can independently verify results.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from decimal import Decimal
from typing import Any


# ── Seed generation ───────────────────────────────────────────────────────────
def generate_server_seed() -> str:
    return secrets.token_hex(32)


def hash_server_seed(server_seed: str) -> str:
    return hashlib.sha256(server_seed.encode()).hexdigest()


def generate_client_seed() -> str:
    return secrets.token_hex(16)


# ── Core HMAC roll ────────────────────────────────────────────────────────────
def _hmac_bytes(server_seed: str, client_seed: str, nonce: int) -> bytes:
    message = f"{client_seed}:{nonce}"
    return hmac.new(
        server_seed.encode(),
        message.encode(),
        hashlib.sha256,
    ).digest()


def roll_float(server_seed: str, client_seed: str, nonce: int) -> float:
    """
    Produce a uniformly distributed float in [0, 1) from the seed triple.
    Uses the first 4 bytes of the HMAC to build a 32-bit integer.
    """
    digest = _hmac_bytes(server_seed, client_seed, nonce)
    value = int.from_bytes(digest[:4], "big")
    return value / (2 ** 32)


def roll_int(
    server_seed: str, client_seed: str, nonce: int, low: int, high: int
) -> int:
    """Uniform integer in [low, high] inclusive."""
    f = roll_float(server_seed, client_seed, nonce)
    return low + int(f * (high - low + 1))


def roll_dice(server_seed: str, client_seed: str, nonce: int) -> int:
    """Roll a single d100 (1–100)."""
    return roll_int(server_seed, client_seed, nonce, 1, 100)


def roll_coin(server_seed: str, client_seed: str, nonce: int) -> str:
    """Flip a coin → 'heads' or 'tails'."""
    f = roll_float(server_seed, client_seed, nonce)
    return "heads" if f < 0.5 else "tails"


def deal_card(server_seed: str, client_seed: str, nonce: int, index: int) -> int:
    """Draw one card from a conceptual 52-card deck (0–51), using nonce+index."""
    return roll_int(server_seed, client_seed, nonce + index, 0, 51)


def draw_roulette(server_seed: str, client_seed: str, nonce: int) -> int:
    """European roulette: 0–36."""
    return roll_int(server_seed, client_seed, nonce, 0, 36)


# ── Verification ──────────────────────────────────────────────────────────────
def verify_bet(
    server_seed: str,
    client_seed: str,
    nonce: int,
    declared_hash: str,
) -> bool:
    """
    Check that the declared server_seed matches the stored hash.
    Called by users who want to verify their results independently.
    """
    return hash_server_seed(server_seed) == declared_hash


def get_verification_info(
    server_seed: str,
    client_seed: str,
    nonce: int,
    seed_hash: str,
) -> dict[str, Any]:
    return {
        "server_seed": server_seed,
        "server_seed_hash": seed_hash,
        "client_seed": client_seed,
        "nonce": nonce,
        "hmac_value": _hmac_bytes(server_seed, client_seed, nonce).hex(),
        "result_float": roll_float(server_seed, client_seed, nonce),
        "verified": verify_bet(server_seed, client_seed, nonce, seed_hash),
    }


# ── Blackjack deck helpers ────────────────────────────────────────────────────
SUITS = ["♠", "♥", "♦", "♣"]
RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]

_CARD_VALUES = {
    "A": 11, "2": 2, "3": 3, "4": 4, "5": 5,
    "6": 6,  "7": 7, "8": 8, "9": 9, "10": 10,
    "J": 10, "Q": 10, "K": 10,
}


def card_from_index(index: int) -> dict[str, Any]:
    suit = SUITS[index // 13]
    rank = RANKS[index % 13]
    return {"rank": rank, "suit": suit, "value": _CARD_VALUES[rank], "display": f"{rank}{suit}"}


def hand_value(cards: list[dict]) -> int:
    total = sum(c["value"] for c in cards)
    aces = sum(1 for c in cards if c["rank"] == "A")
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def hand_display(cards: list[dict]) -> str:
    return " ".join(c["display"] for c in cards)
