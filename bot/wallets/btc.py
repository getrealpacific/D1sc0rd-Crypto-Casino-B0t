"""
wallets/btc.py
Bitcoin wallet using BlockCypher API for chain queries.
Address generation uses pure Python (hashlib + base58).
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets
from decimal import Decimal

import aiohttp

from .base import BaseWallet, AddressInfo, derive_child_key

logger = logging.getLogger("casino_bot.wallet.btc")

# secp256k1 curve order
_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_Gx = 0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798
_Gy = 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8
_P  = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F


def _point_add(P, Q):
    if P is None: return Q
    if Q is None: return P
    if P[0] == Q[0]:
        if P[1] != Q[1]: return None
        m = (3 * P[0] * P[0]) * pow(2 * P[1], _P - 2, _P) % _P
    else:
        m = (Q[1] - P[1]) * pow(Q[0] - P[0], _P - 2, _P) % _P
    x = (m * m - P[0] - Q[0]) % _P
    y = (m * (P[0] - x) - P[1]) % _P
    return (x, y)


def _point_mul(k: int, P):
    R = None
    while k:
        if k & 1:
            R = _point_add(R, P)
        P = _point_add(P, P)
        k >>= 1
    return R


def _privkey_to_pubkey(privkey_bytes: bytes) -> bytes:
    k = int.from_bytes(privkey_bytes, "big")
    point = _point_mul(k, (_Gx, _Gy))
    prefix = b"\x02" if point[1] % 2 == 0 else b"\x03"
    return prefix + point[0].to_bytes(32, "big")


BASE58_ALPHABET = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _base58check(payload: bytes) -> str:
    checksum = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    data = payload + checksum
    count = 0
    for byte in data:
        if byte == 0:
            count += 1
        else:
            break
    num = int.from_bytes(data, "big")
    result = []
    while num:
        num, rem = divmod(num, 58)
        result.append(BASE58_ALPHABET[rem:rem+1])
    return (b"1" * count + b"".join(reversed(result))).decode()


def _pubkey_to_p2pkh_address(pubkey: bytes, version: int = 0x00) -> str:
    """version=0x00 for mainnet BTC, 0x30 for LTC mainnet."""
    sha256 = hashlib.sha256(pubkey).digest()
    ripemd = hashlib.new("ripemd160", sha256).digest()
    return _base58check(bytes([version]) + ripemd)


def _privkey_to_wif(privkey_bytes: bytes, compressed: bool = True) -> str:
    payload = b"\x80" + privkey_bytes
    if compressed:
        payload += b"\x01"
    return _base58check(payload)


class BTCWallet(BaseWallet):
    currency = "BTC"

    def __init__(self, master_seed_hex: str | None, api_token: str = "") -> None:
        self._master_seed = master_seed_hex
        self._api_token = api_token
        self._base_url = "https://api.blockcypher.com/v1/btc/main"

    def _derive_privkey(self, index: int) -> bytes:
        if self._master_seed:
            return derive_child_key(self._master_seed, f"m/44'/0'/0'/0/{index}")
        # Fallback: deterministic random (development only)
        return hashlib.sha256(f"btc_fallback_{index}".encode()).digest()

    def generate_deposit_address(self, user_id: int, index: int) -> AddressInfo:
        path = f"m/44'/0'/0'/{user_id % 1000}/{index}"
        privkey = self._derive_privkey(user_id * 1000 + index)
        pubkey = _privkey_to_pubkey(privkey)
        address = _pubkey_to_p2pkh_address(pubkey, version=0x00)
        return AddressInfo(
            address=address,
            private_key_hex=privkey.hex(),
            derivation_path=path,
            currency="BTC",
        )

    def validate_address(self, address: str) -> bool:
        return (
            (address.startswith("1") or address.startswith("3") or
             address.startswith("bc1"))
            and 25 <= len(address) <= 62
        )

    # ── BlockCypher API ───────────────────────────────────────────────────────
    async def _api_get(self, endpoint: str) -> dict:
        params = {}
        if self._api_token:
            params["token"] = self._api_token
        url = f"{self._base_url}{endpoint}"
        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    logger.warning("BlockCypher BTC %s → %d: %s", endpoint, resp.status, text)
                    return {}
                return await resp.json()

    async def get_balance(self, address: str) -> Decimal:
        data = await self._api_get(f"/addrs/{address}/balance")
        satoshis = data.get("balance", 0)
        return Decimal(satoshis) / Decimal("1e8")

    async def get_transactions(self, address: str) -> list[dict]:
        data = await self._api_get(f"/addrs/{address}/full?limit=50")
        txs = data.get("txs", [])
        results = []
        for tx in txs:
            # Find outputs to our address
            for out in tx.get("outputs", []):
                if address in out.get("addresses", []):
                    results.append({
                        "txid": tx["hash"],
                        "amount": Decimal(out["value"]) / Decimal("1e8"),
                        "confirmations": tx.get("confirmations", 0),
                        "address": address,
                    })
        return results

    async def send(self, private_key_hex: str, to_address: str, amount: Decimal) -> str:
        """
        In production: build, sign and broadcast a raw transaction.
        Here we delegate to BlockCypher's transaction signing endpoint.
        This is a simplified implementation — for production use a full
        Bitcoin transaction library (e.g. python-bitcoinlib).
        """
        logger.info("BTC send: %s to %s", amount, to_address)
        raise NotImplementedError(
            "Implement raw transaction signing for production. "
            "Consider using python-bitcoinlib or the BlockCypher TX API."
        )
