"""
wallets/sol.py
Solana wallet.
Key generation: Ed25519 via hashlib derivation (no nacl dependency at runtime).
Chain queries: Solana JSON-RPC.

For production, use `solders` or `solana-py` which provide proper BIP-32
derivation for Solana (ed25519 slip-0010).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import struct
from decimal import Decimal

import aiohttp

from .base import BaseWallet, AddressInfo

logger = logging.getLogger("casino_bot.wallet.sol")

# Base58 alphabet (Bitcoin style, same as Solana)
_ALPHA = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _b58encode(data: bytes) -> str:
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
        result.append(_ALPHA[rem:rem+1])
    return (b"1" * count + b"".join(reversed(result))).decode()


def _slip0010_derive(seed: bytes, path: str) -> bytes:
    """
    SLIP-0010 ed25519 key derivation.
    All derivation is hardened for ed25519.
    """
    I = hmac.new(b"ed25519 seed", seed, hashlib.sha512).digest()
    key, chain = I[:32], I[32:]

    for component in path.strip("/").split("/")[1:]:
        index = int(component.rstrip("'")) + 0x80000000
        data = b"\x00" + key + struct.pack(">I", index)
        I = hmac.new(chain, data, hashlib.sha512).digest()
        key, chain = I[:32], I[32:]

    return key


# Pure-Python Ed25519 point arithmetic (RFC 8032)
# This is correct but slow; for production use cryptography or PyNaCl.
_q = 2**255 - 19
_d = -121665 * pow(121666, _q - 2, _q) % _q
_I = pow(2, (_q - 1) // 4, _q)


def _modp_inv(x): return pow(x, _q - 2, _q)
def _clamp(k):
    k[0] &= 248; k[31] &= 127; k[31] |= 64; return k


_By = 4 * _modp_inv(5) % _q
_Bx = ((_By * _By - 1) * _modp_inv(_d * _By * _By + 1)) % _q
# Ensure correct sign
if _Bx & 1:
    _Bx = _q - _Bx
_B = (_Bx, _By, 1, _Bx * _By % _q)


def _add(P, Q):
    A = (P[1] - P[0]) * (Q[1] - Q[0]) % _q
    B = (P[1] + P[0]) * (Q[1] + Q[0]) % _q
    C = 2 * P[3] * Q[3] * _d % _q
    D = 2 * P[2] * Q[2] % _q
    E = B - A; F = D - C; G = D + C; H = B + A
    return (E*F % _q, G*H % _q, F*G % _q, E*H % _q)


def _mul(s, P):
    Q = (0, 1, 1, 0)
    while s:
        if s & 1:
            Q = _add(Q, P)
        P = _add(P, P)
        s >>= 1
    return Q


def _compress(P) -> bytes:
    zi = _modp_inv(P[2])
    x = P[0] * zi % _q
    y = P[1] * zi % _q
    b = y.to_bytes(32, "little")
    b = bytearray(b)
    b[31] ^= (x & 1) << 7
    return bytes(b)


def _ed25519_public_key(privkey_bytes: bytes) -> bytes:
    h = bytearray(hashlib.sha512(privkey_bytes).digest())
    a = _clamp(h[:32])
    A = _mul(int.from_bytes(a, "little"), _B)
    return _compress(A)


class SOLWallet(BaseWallet):
    currency = "SOL"

    def __init__(self, master_seed_hex: str | None, rpc_url: str = "") -> None:
        self._master_seed = master_seed_hex
        self._rpc_url = rpc_url or "https://api.mainnet-beta.solana.com"

    def _derive_privkey(self, index: int) -> bytes:
        if self._master_seed:
            seed = bytes.fromhex(self._master_seed)
            return _slip0010_derive(seed, f"m/44'/501'/{index}'/0'")
        # Fallback: deterministic (dev only)
        return hashlib.sha256(f"sol_fallback_{index}".encode()).digest()

    def generate_deposit_address(self, user_id: int, index: int) -> AddressInfo:
        path = f"m/44'/501'/{user_id % 10000}'/0'"
        privkey = self._derive_privkey(user_id * 1000 + index)
        pubkey = _ed25519_public_key(privkey)
        address = _b58encode(pubkey)
        return AddressInfo(
            address=address,
            private_key_hex=privkey.hex(),
            derivation_path=path,
            currency="SOL",
        )

    def validate_address(self, address: str) -> bool:
        try:
            # Solana addresses are base58-encoded 32-byte public keys (43-44 chars)
            return 32 <= len(address) <= 44 and all(c in _ALPHA.decode() for c in address)
        except Exception:
            return False

    # ── Solana RPC ────────────────────────────────────────────────────────────
    async def _rpc(self, method: str, params: list) -> dict:
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        async with aiohttp.ClientSession() as session:
            async with session.post(
                self._rpc_url,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                data = await resp.json()
                return data.get("result", {})

    async def get_balance(self, address: str) -> Decimal:
        result = await self._rpc("getBalance", [address])
        lamports = result.get("value", 0) if isinstance(result, dict) else 0
        return Decimal(lamports) / Decimal("1e9")

    async def get_transactions(self, address: str) -> list[dict]:
        # Get signatures for address
        sigs = await self._rpc(
            "getSignaturesForAddress",
            [address, {"limit": 20}],
        )
        if not isinstance(sigs, list):
            return []

        results = []
        for sig_info in sigs[:10]:  # limit API calls
            sig = sig_info.get("signature")
            if not sig:
                continue
            tx = await self._rpc("getTransaction", [sig, {"encoding": "json"}])
            if not tx:
                continue
            meta = tx.get("meta", {})
            if meta.get("err"):
                continue
            # Find SOL transfer to our address
            account_keys = tx.get("transaction", {}).get("message", {}).get("accountKeys", [])
            pre_balances = meta.get("preBalances", [])
            post_balances = meta.get("postBalances", [])
            for i, key in enumerate(account_keys):
                if key == address and i < len(pre_balances) and i < len(post_balances):
                    diff = post_balances[i] - pre_balances[i]
                    if diff > 0:
                        results.append({
                            "txid": sig,
                            "amount": Decimal(diff) / Decimal("1e9"),
                            "confirmations": 1,  # Solana finalised = confirmed
                            "address": address,
                        })
        return results

    async def send(self, private_key_hex: str, to_address: str, amount: Decimal) -> str:
        """
        Build and sign a Solana SOL transfer transaction.
        For production, use `solders` or `solana-py` for proper transaction serialisation.
        """
        raise NotImplementedError(
            "Implement SOL transaction signing with `solders` for production."
        )
