"""
wallets/ltc.py
Litecoin wallet. Shares all secp256k1 math with BTC but uses:
  - version byte 0x30 for P2PKH addresses ('L' prefix)
  - BlockCypher LTC endpoint
"""
from __future__ import annotations

import hashlib
import logging
from decimal import Decimal

import aiohttp

from .base import AddressInfo, derive_child_key
from .btc import (
    BTCWallet, _privkey_to_pubkey, _pubkey_to_p2pkh_address,
    _privkey_to_wif,
)

logger = logging.getLogger("casino_bot.wallet.ltc")


class LTCWallet(BTCWallet):
    currency = "LTC"

    def __init__(self, master_seed_hex: str | None, api_token: str = "") -> None:
        super().__init__(master_seed_hex, api_token)
        self._base_url = "https://api.blockcypher.com/v1/ltc/main"

    def _derive_privkey(self, index: int) -> bytes:
        if self._master_seed:
            return derive_child_key(self._master_seed, f"m/44'/2'/0'/0/{index}")
        return hashlib.sha256(f"ltc_fallback_{index}".encode()).digest()

    def generate_deposit_address(self, user_id: int, index: int) -> AddressInfo:
        path = f"m/44'/2'/0'/{user_id % 1000}/{index}"
        privkey = self._derive_privkey(user_id * 1000 + index)
        pubkey = _privkey_to_pubkey(privkey)
        # LTC mainnet P2PKH: version byte 0x30 → 'L' prefix
        address = _pubkey_to_p2pkh_address(pubkey, version=0x30)
        return AddressInfo(
            address=address,
            private_key_hex=privkey.hex(),
            derivation_path=path,
            currency="LTC",
        )

    def validate_address(self, address: str) -> bool:
        return (
            (address.startswith("L") or address.startswith("M") or
             address.startswith("ltc1"))
            and 26 <= len(address) <= 62
        )
