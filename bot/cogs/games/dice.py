"""
cogs/games/dice.py
Dice game — predict whether the roll will be above or below a target number.
Roll range: 1–100.  House edge applied via target thresholds.
"""
from __future__ import annotations

import logging
from decimal import Decimal

import discord
from discord import app_commands
from discord.ext import commands

from config import Config
from utils import (
    validate_bet, is_banned, game_cooldown,
    roll_dice, casino_embed, fmt_currency, game_result_emoji,
    GREEN, RED, GOLD,
)

logger = logging.getLogger("casino_bot.games.dice")

# Payout multipliers adjusted for house edge
# e.g. bet "under 50" wins ~49% of rolls → payout ≈ 1.96×  (minus house edge)
_HOUSE_EDGE = float(Config.HOUSE_EDGE)


def _calculate_payout(multiplier: float, bet: Decimal) -> Decimal:
    """Apply house edge to multiplier and return gross payout (bet + profit)."""
    adjusted = multiplier * (1 - _HOUSE_EDGE)
    return (bet * Decimal(str(adjusted))).quantize(Decimal("1e-8"))


class DiceCog(commands.Cog, name="Dice"):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def db(self):
        return self.bot.db

    @property
    def house(self):
        return self.bot.house_wallet

    # ── /dice ─────────────────────────────────────────────────────────────────
    @app_commands.command(name="dice", description="Roll the dice. Bet over or under a number.")
    @app_commands.describe(
        currency="Currency to bet (BTC/LTC/SOL)",
        amount="Amount to bet",
        prediction="over or under",
        target="Target number (2–98)",
    )
    @app_commands.choices(
        currency=[
            app_commands.Choice(name="Bitcoin (BTC)", value="BTC"),
            app_commands.Choice(name="Litecoin (LTC)", value="LTC"),
            app_commands.Choice(name="Solana (SOL)", value="SOL"),
        ],
        prediction=[
            app_commands.Choice(name="Over", value="over"),
            app_commands.Choice(name="Under", value="under"),
        ],
    )
    @app_commands.checks.cooldown(1, Config.GLOBAL_COOLDOWN_SECONDS, key=lambda i: i.user.id)
    async def dice(
        self,
        interaction: discord.Interaction,
        currency: str,
        amount: str,
        prediction: str,
        target: app_commands.Range[int, 2, 98],
    ) -> None:
        await interaction.response.defer(ephemeral=False)
        user = interaction.user

        # ── Guard checks ──────────────────────────────────────────────────────
        if await is_banned(self.db, user.id):
            return await interaction.followup.send("🚫 You are banned.", ephemeral=True)

        await self.bot.wallet_service.ensure_user(user.id, str(user))

        try:
            bet = Decimal(amount)
        except Exception:
            return await interaction.followup.send("❌ Invalid bet amount.", ephemeral=True)

        balance = await self.db.get_balance(user.id, currency)
        err = validate_bet(bet, balance, Config.MIN_BET, Config.MAX_BET)
        if err:
            return await interaction.followup.send(f"❌ {err}", ephemeral=True)

        # ── Seed & nonce ──────────────────────────────────────────────────────
        seed_row = await self.db.get_active_seed(user.id)
        server_seed = seed_row["server_seed"]
        client_seed = seed_row["client_seed"]
        nonce = await self.db.increment_nonce(user.id)

        # ── Roll ──────────────────────────────────────────────────────────────
        roll = roll_dice(server_seed, client_seed, nonce)

        if prediction == "over":
            win = roll > target
            win_chance = (100 - target) / 100
        else:  # under
            win = roll < target
            win_chance = target / 100

        # Multiplier = 1/win_chance (fair), house edge applied
        multiplier = 1 / win_chance if win_chance > 0 else 1
        payout = _calculate_payout(multiplier, bet) if win else Decimal("0")
        profit = payout - bet

        result_str = "win" if win else "loss"

        # ── Database transaction ───────────────────────────────────────────────
        async with self.db.acquire() as conn:
            async with conn.transaction():
                # Debit bet
                await self.db.debit_balance(user.id, currency, bet, conn)

                if win:
                    await self.db.credit_balance(user.id, currency, payout, conn)

                # Record bet
                bet_row = await self.db.record_bet(
                    discord_id=user.id,
                    game="dice",
                    currency=currency,
                    bet_amount=bet,
                    payout_amount=payout,
                    result=result_str,
                    details={
                        "roll": roll,
                        "target": target,
                        "prediction": prediction,
                        "multiplier": round(multiplier, 4),
                    },
                    server_seed=server_seed,
                    client_seed=client_seed,
                    nonce=nonce,
                    seed_hash=seed_row["server_seed_hash"],
                    conn=conn,
                )

                # House accounting
                if win:
                    await self.house.settle_win(
                        user.id, currency, payout, profit, bet_row["id"], conn
                    )
                else:
                    await self.house.settle_loss(
                        user.id, currency, bet, bet_row["id"], conn
                    )

                # Update user stats
                await self.db.update_user_stats(
                    user.id, bet, payout if win else Decimal("0"),
                    bet if not win else Decimal("0"), conn,
                )

        new_balance = await self.db.get_balance(user.id, currency)
        emoji = game_result_emoji(result_str)
        color = GREEN if win else RED

        embed = casino_embed(
            title=f"{emoji} Dice — {'WIN' if win else 'LOSS'}",
            color=color,
            fields=[
                {"name": "🎲 Roll",     "value": f"**{roll}**/100",         "inline": True},
                {"name": "🎯 Prediction", "value": f"{prediction.upper()} {target}", "inline": True},
                {"name": "🏆 Result",   "value": "WIN ✅" if win else "LOSS ❌", "inline": True},
                {"name": "💰 Bet",      "value": fmt_currency(bet, currency),     "inline": True},
                {"name": "💵 Payout",   "value": fmt_currency(payout, currency),  "inline": True},
                {"name": "📊 Balance",  "value": fmt_currency(new_balance, currency), "inline": True},
            ],
            footer=f"Bet #{bet_row['id']} | Nonce: {nonce} | Seed hash: {seed_row['server_seed_hash'][:16]}…",
        )
        await interaction.followup.send(embed=embed)
        await self.db.audit("dice_played", actor_id=user.id, details={
            "result": result_str, "currency": currency,
            "bet": str(bet), "roll": roll,
        })


async def setup(bot) -> None:
    await bot.add_cog(DiceCog(bot))
