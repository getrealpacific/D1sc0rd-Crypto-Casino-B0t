"""
wallets/base.py
Abstract base class for all coin wallets.
Concrete implementations live in btc.py, ltc.py, sol.py.
"""
from __future__ import annotations

import hashlib
import hmac
import struct
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal


@dataclass
class AddressInfo:
    address: str
    private_key_hex: str
    derivation_path: str
    currency: str


class BaseWallet(ABC):
    """
    All coin wallets must implement these methods.
    """

    currency: str = ""

    @abstractmethod
    def generate_deposit_address(self, user_id: int, index: int) -> AddressInfo:
        """Deterministically derive a deposit address for (user_id, index)."""
        ...

    @abstractmethod
    async def get_balance(self, address: str) -> Decimal:
        """Return the confirmed balance of an address in base units (BTC, LTC, SOL)."""
        ...

    @abstractmethod
    async def get_transactions(self, address: str) -> list[dict]:
        """Return a list of transactions for the address."""
        ...

    @abstractmethod
    async def send(self, private_key_hex: str, to_address: str, amount: Decimal) -> str:
        """Broadcast a transaction. Returns the txid."""
        ...

    @abstractmethod
    def validate_address(self, address: str) -> bool:
        """Return True if the address is structurally valid."""
        ...


# ── Minimal HD derivation (BIP-32 style, pure Python) ────────────────────────
# Used to derive child keys from a master seed without any external dep.

def _hmac_sha512(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha512).digest()


def derive_child_key(master_seed_hex: str, path: str) -> bytes:
    """
    Extremely simplified BIP-32 private key derivation.
    Returns 32 raw private key bytes.
    Only supports hardened derivation at depth 1 for simplicity.
    """
    seed = bytes.fromhex(master_seed_hex)
    # Generate master key
    I = _hmac_sha512(b"Bitcoin seed", seed)
    master_key = I[:32]
    master_chain = I[32:]

    key = master_key
    chain = master_chain

    for component in path.strip("/").split("/")[1:]:  # skip 'm'
        hardened = component.endswith("'")
        index = int(component.rstrip("'"))
        if hardened:
            index += 0x80000000
        if hardened:
            data = b"\x00" + key + struct.pack(">I", index)
        else:
            # Compressed public key would go here in full BIP-32
            data = key + struct.pack(">I", index)
        I = _hmac_sha512(chain, data)
        il = int.from_bytes(I[:32], "big")
        key_int = (il + int.from_bytes(key, "big")) % (
            0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
        )
        key = key_int.to_bytes(32, "big")
        chain = I[32:]

    return key
