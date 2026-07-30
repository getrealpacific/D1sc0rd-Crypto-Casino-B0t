"""
cogs/games/coinflip.py
Coin flip — pick heads or tails. 2× payout minus house edge.
"""
from __future__ import annotations

import logging
from decimal import Decimal

import discord
from discord import app_commands
from discord.ext import commands

from config import Config
from utils import (
    validate_bet, is_banned,
    roll_coin, casino_embed, fmt_currency, game_result_emoji,
    GREEN, RED, GOLD,
)

logger = logging.getLogger("casino_bot.games.coinflip")

_PAYOUT_MULTIPLIER = Decimal("2") * (Decimal("1") - Config.HOUSE_EDGE)


class CoinflipCog(commands.Cog, name="Coinflip"):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def db(self):
        return self.bot.db

    @property
    def house(self):
        return self.bot.house_wallet

    @app_commands.command(name="coinflip", description="Flip a coin — heads or tails!")
    @app_commands.describe(
        currency="Currency to bet",
        amount="Amount to bet",
        choice="heads or tails",
    )
    @app_commands.choices(
        currency=[
            app_commands.Choice(name="Bitcoin (BTC)", value="BTC"),
            app_commands.Choice(name="Litecoin (LTC)", value="LTC"),
            app_commands.Choice(name="Solana (SOL)", value="SOL"),
        ],
        choice=[
            app_commands.Choice(name="Heads 🪙", value="heads"),
            app_commands.Choice(name="Tails 🪙", value="tails"),
        ],
    )
    @app_commands.checks.cooldown(1, Config.GLOBAL_COOLDOWN_SECONDS, key=lambda i: i.user.id)
    async def coinflip(
        self,
        interaction: discord.Interaction,
        currency: str,
        amount: str,
        choice: str,
    ) -> None:
        await interaction.response.defer()
        user = interaction.user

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

        seed_row = await self.db.get_active_seed(user.id)
        server_seed = seed_row["server_seed"]
        client_seed = seed_row["client_seed"]
        nonce = await self.db.increment_nonce(user.id)

        flip_result = roll_coin(server_seed, client_seed, nonce)
        win = flip_result == choice
        payout = (bet * _PAYOUT_MULTIPLIER).quantize(Decimal("1e-8")) if win else Decimal("0")
        profit = payout - bet
        result_str = "win" if win else "loss"

        async with self.db.acquire() as conn:
            async with conn.transaction():
                await self.db.debit_balance(user.id, currency, bet, conn)
                if win:
                    await self.db.credit_balance(user.id, currency, payout, conn)

                bet_row = await self.db.record_bet(
                    discord_id=user.id,
                    game="coinflip",
                    currency=currency,
                    bet_amount=bet,
                    payout_amount=payout,
                    result=result_str,
                    details={"flip": flip_result, "choice": choice},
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
        coin_emoji = "🪙" if flip_result == "heads" else "🔄"
        result_emoji = "✅" if win else "❌"

        embed = casino_embed(
            title=f"{game_result_emoji(result_str)} Coinflip — {'WIN' if win else 'LOSS'}",
            color=GREEN if win else RED,
            fields=[
                {"name": "🪙 Result",   "value": f"**{flip_result.upper()}** {coin_emoji}", "inline": True},
                {"name": "🎯 Your Pick","value": choice.upper(),           "inline": True},
                {"name": "🏆 Outcome",  "value": f"{'WIN' if win else 'LOSS'} {result_emoji}", "inline": True},
                {"name": "💰 Bet",      "value": fmt_currency(bet, currency),    "inline": True},
                {"name": "💵 Payout",   "value": fmt_currency(payout, currency), "inline": True},
                {"name": "📊 Balance",  "value": fmt_currency(new_balance, currency), "inline": True},
            ],
            footer=f"Bet #{bet_row['id']} | Nonce: {nonce}",
        )
        await interaction.followup.send(embed=embed)


async def setup(bot) -> None:
    await bot.add_cog(CoinflipCog(bot))
