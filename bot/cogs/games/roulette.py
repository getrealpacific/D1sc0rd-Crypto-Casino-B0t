"""
cogs/games/roulette.py
European Roulette (0–36, single zero).
Supported bet types: number, red/black, even/odd, low/high, dozen, column.
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from config import Config
from utils import (
    validate_bet, is_banned,
    draw_roulette, casino_embed, fmt_currency, game_result_emoji,
    GREEN, RED, GOLD,
)

logger = logging.getLogger("casino_bot.games.roulette")

# European roulette wheel colours
_RED_NUMBERS = {1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36}
_BLACK_NUMBERS = {2,4,6,8,10,11,13,15,17,20,22,24,26,28,29,31,33,35}

# Payouts (multiplier on top of bet, so net payout = bet * (multiplier+1))
_PAYOUTS: dict[str, int] = {
    "number":  35,  # 35:1
    "red":      1,  # 1:1
    "black":    1,
    "even":     1,
    "odd":      1,
    "low":      1,  # 1–18
    "high":     1,  # 19–36
    "dozen1":   2,  # 1–12
    "dozen2":   2,  # 13–24
    "dozen3":   2,  # 25–36
    "col1":     2,  # 1,4,7,...,34
    "col2":     2,
    "col3":     2,
}

_HE = Decimal("1") - Config.HOUSE_EDGE


def _check_win(spin: int, bet_type: str, number: int | None) -> bool:
    if bet_type == "number":
        return spin == number
    if bet_type == "red":
        return spin in _RED_NUMBERS
    if bet_type == "black":
        return spin in _BLACK_NUMBERS
    if bet_type == "even":
        return spin != 0 and spin % 2 == 0
    if bet_type == "odd":
        return spin != 0 and spin % 2 == 1
    if bet_type == "low":
        return 1 <= spin <= 18
    if bet_type == "high":
        return 19 <= spin <= 36
    if bet_type == "dozen1":
        return 1 <= spin <= 12
    if bet_type == "dozen2":
        return 13 <= spin <= 24
    if bet_type == "dozen3":
        return 25 <= spin <= 36
    if bet_type == "col1":
        return spin != 0 and spin % 3 == 1
    if bet_type == "col2":
        return spin != 0 and spin % 3 == 2
    if bet_type == "col3":
        return spin != 0 and spin % 3 == 0
    return False


def _spin_colour(n: int) -> str:
    if n == 0:
        return "🟢"
    if n in _RED_NUMBERS:
        return "🔴"
    return "⚫"


class RouletteCog(commands.Cog, name="Roulette"):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def db(self):
        return self.bot.db

    @property
    def house(self):
        return self.bot.house_wallet

    @app_commands.command(name="roulette", description="Spin the European roulette wheel.")
    @app_commands.describe(
        currency="Currency to bet",
        amount="Amount to bet",
        bet_type="Type of bet",
        number="Specific number (0–36), required for 'number' bet type",
    )
    @app_commands.choices(
        currency=[
            app_commands.Choice(name="Bitcoin (BTC)", value="BTC"),
            app_commands.Choice(name="Litecoin (LTC)", value="LTC"),
            app_commands.Choice(name="Solana (SOL)", value="SOL"),
        ],
        bet_type=[
            app_commands.Choice(name="🎯 Straight Number (35:1)", value="number"),
            app_commands.Choice(name="🔴 Red (1:1)",              value="red"),
            app_commands.Choice(name="⚫ Black (1:1)",             value="black"),
            app_commands.Choice(name="2️⃣ Even (1:1)",             value="even"),
            app_commands.Choice(name="1️⃣ Odd (1:1)",              value="odd"),
            app_commands.Choice(name="⬇️ Low 1–18 (1:1)",         value="low"),
            app_commands.Choice(name="⬆️ High 19–36 (1:1)",       value="high"),
            app_commands.Choice(name="1st Dozen 1–12 (2:1)",      value="dozen1"),
            app_commands.Choice(name="2nd Dozen 13–24 (2:1)",     value="dozen2"),
            app_commands.Choice(name="3rd Dozen 25–36 (2:1)",     value="dozen3"),
            app_commands.Choice(name="Column 1 (2:1)",            value="col1"),
            app_commands.Choice(name="Column 2 (2:1)",            value="col2"),
            app_commands.Choice(name="Column 3 (2:1)",            value="col3"),
        ],
    )
    @app_commands.checks.cooldown(1, Config.GLOBAL_COOLDOWN_SECONDS, key=lambda i: i.user.id)
    async def roulette(
        self,
        interaction: discord.Interaction,
        currency: str,
        amount: str,
        bet_type: str,
        number: app_commands.Range[int, 0, 36] | None = None,
    ) -> None:
        await interaction.response.defer()
        user = interaction.user

        if await is_banned(self.db, user.id):
            return await interaction.followup.send("🚫 You are banned.", ephemeral=True)

        if bet_type == "number" and number is None:
            return await interaction.followup.send(
                "❌ You must specify a number (0–36) for a straight-number bet.", ephemeral=True
            )

        await self.bot.wallet_service.ensure_user(user.id, str(user))

        try:
            bet = Decimal(amount)
        except Exception:
            return await interaction.followup.send("❌ Invalid bet amount.", ephemeral=True)

        balance = await self.db.get_balance(user.id, currency)
        err = validate_bet(bet, balance, Config.MIN_BET, Config.MAX_BET)
        if err:
            return await interaction.followup.send(f"❌ {err}", ephemeral=True)

        seed_row = await self.db.get_active_seed(user.id)
        server_seed = seed_row["server_seed"]
        client_seed = seed_row["client_seed"]
        nonce = await self.db.increment_nonce(user.id)

        spin = draw_roulette(server_seed, client_seed, nonce)
        win = _check_win(spin, bet_type, number)
        multiplier = _PAYOUTS.get(bet_type, 1)

        if win:
            gross = bet * (Decimal(multiplier) + Decimal("1")) * _HE
            payout = gross.quantize(Decimal("1e-8"))
        else:
            payout = Decimal("0")

        profit = payout - bet
        result_str = "win" if win else "loss"

        async with self.db.acquire() as conn:
            async with conn.transaction():
                await self.db.debit_balance(user.id, currency, bet, conn)
                if win:
                    await self.db.credit_balance(user.id, currency, payout, conn)

                bet_row = await self.db.record_bet(
                    discord_id=user.id,
                    game="roulette",
                    currency=currency,
                    bet_amount=bet,
                    payout_amount=payout,
                    result=result_str,
                    details={
                        "spin": spin,
                        "colour": "green" if spin == 0 else ("red" if spin in _RED_NUMBERS else "black"),
                        "bet_type": bet_type,
                        "number": number,
                        "multiplier": multiplier,
                    },
                    server_seed=server_seed,
                    client_seed=client_seed,
                    nonce=nonce,
                    seed_hash=seed_row["server_seed_hash"],
                    conn=conn,
                )

                if win:
                    await self.house.settle_win(user.id, currency, payout, profit, bet_row["id"], conn)
                else:
                    await self.house.settle_loss(user.id, currency, bet, bet_row["id"], conn)

                await self.db.update_user_stats(
                    user.id, bet,
                    payout if win else Decimal("0"),
                    bet if not win else Decimal("0"),
                    conn,
                )

        new_balance = await self.db.get_balance(user.id, currency)
        colour_emoji = _spin_colour(spin)

        bet_label = {
            "number": f"Number {number}", "red": "Red", "black": "Black",
            "even": "Even", "odd": "Odd", "low": "Low (1–18)", "high": "High (19–36)",
            "dozen1": "1st Dozen", "dozen2": "2nd Dozen", "dozen3": "3rd Dozen",
            "col1": "Column 1", "col2": "Column 2", "col3": "Column 3",
        }.get(bet_type, bet_type)

        embed = casino_embed(
            title=f"🎡 Roulette — {'WIN' if win else 'LOSS'} {game_result_emoji(result_str)}",
            color=GREEN if win else RED,
            fields=[
                {"name": "🎡 Spin",      "value": f"{colour_emoji} **{spin}**",           "inline": True},
                {"name": "🎯 Your Bet",  "value": bet_label,                               "inline": True},
                {"name": "📈 Multiplier","value": f"{multiplier}:1",                       "inline": True},
                {"name": "💰 Bet",       "value": fmt_currency(bet, currency),             "inline": True},
                {"name": "💵 Payout",    "value": fmt_currency(payout, currency),          "inline": True},
                {"name": "📊 Balance",   "value": fmt_currency(new_balance, currency),     "inline": True},
            ],
            footer=f"Bet #{bet_row['id']} | Nonce: {nonce}",
        )
        await interaction.followup.send(embed=embed)


async def setup(bot) -> None:
    await bot.add_cog(RouletteCog(bot))
