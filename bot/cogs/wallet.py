"""
cogs/wallet.py
User-facing wallet commands:
  /withdraw  /cancelwithdrawal
"""
from __future__ import annotations

import logging
from decimal import Decimal

import discord
from discord import app_commands
from discord.ext import commands

from config import Config
from utils import (
    is_banned, casino_embed, error_embed, success_embed,
    fmt, fmt_currency, tx_status_emoji, ConfirmView,
    GOLD, RED, GREEN, BLUE,
)

logger = logging.getLogger("casino_bot.wallet_cog")


class WalletCog(commands.Cog, name="Wallet"):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def db(self):
        return self.bot.db

    # ── /withdraw ─────────────────────────────────────────────────────────────
    @app_commands.command(name="withdraw", description="Withdraw crypto to an external address.")
    @app_commands.describe(
        currency="Currency to withdraw",
        amount="Amount to withdraw",
        address="Destination wallet address",
    )
    @app_commands.choices(currency=[
        app_commands.Choice(name="Bitcoin (BTC)", value="BTC"),
        app_commands.Choice(name="Litecoin (LTC)", value="LTC"),
        app_commands.Choice(name="Solana (SOL)", value="SOL"),
    ])
    @app_commands.checks.cooldown(
        1, Config.WITHDRAWAL_COOLDOWN_SECONDS, key=lambda i: i.user.id
    )
    async def withdraw(
        self,
        interaction: discord.Interaction,
        currency: str,
        amount: str,
        address: str,
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        user = interaction.user

        if await is_banned(self.db, user.id):
            return await interaction.followup.send("🚫 You are banned.", ephemeral=True)

        await self.bot.wallet_service.ensure_user(user.id, str(user))

        try:
            amt = Decimal(amount)
        except Exception:
            return await interaction.followup.send("❌ Invalid amount.", ephemeral=True)

        # Show confirmation prompt
        fee_est = Decimal("0.0001") if currency in ("BTC", "LTC") else Decimal("0.000005")
        net = amt - fee_est

        confirm_embed = casino_embed(
            title="⚠️ Confirm Withdrawal",
            color=GOLD,
            fields=[
                {"name": "Currency",      "value": currency,                "inline": True},
                {"name": "Amount",        "value": fmt(amt),                "inline": True},
                {"name": "Network Fee",   "value": fmt(fee_est),            "inline": True},
                {"name": "Net You Receive","value": fmt(net) if net > 0 else "Too small","inline": True},
                {"name": "To Address",    "value": f"`{address}`",          "inline": False},
            ],
            footer="Withdrawals are reviewed before processing. Tap Confirm to proceed.",
        )
        view = ConfirmView(user.id, timeout=60)
        msg = await interaction.followup.send(embed=confirm_embed, view=view, ephemeral=True)
        await view.wait()

        if not view.confirmed:
            return  # Message already edited by the view

        result = await self.bot.wallet_service.request_withdrawal(
            discord_id=user.id,
            currency=currency,
            amount=amt,
            to_address=address,
        )

        if not result["ok"]:
            return await interaction.followup.send(
                embed=error_embed("Withdrawal Failed", result["error"]), ephemeral=True
            )

        wd = result["withdrawal"]
        embed = success_embed(
            "Withdrawal Submitted ✅",
            f"Your withdrawal of **{fmt(result['net'])} {currency}** has been queued.\n\n"
            f"**Withdrawal ID:** `#{wd['id']}`\n"
            f"**To:** `{address}`\n"
            f"**Status:** Pending admin approval\n\n"
            f"You will be notified when it is processed.",
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

        # Notify log channel if configured
        await self._log_withdrawal(wd, user)

    async def _log_withdrawal(self, wd: dict, user: discord.User) -> None:
        if not Config.LOG_CHANNEL_ID:
            return
        channel = self.bot.get_channel(Config.LOG_CHANNEL_ID)
        if not channel:
            return
        embed = casino_embed(
            title="📤 New Withdrawal Request",
            color=GOLD,
            fields=[
                {"name": "User",       "value": f"{user} (`{user.id}`)", "inline": True},
                {"name": "Currency",   "value": wd["currency"],           "inline": True},
                {"name": "Amount",     "value": fmt(wd["amount"]),        "inline": True},
                {"name": "To Address", "value": f"`{wd['to_address']}`",  "inline": False},
                {"name": "WD ID",      "value": f"#{wd['id']}",           "inline": True},
            ],
        )
        try:
            await channel.send(embed=embed)
        except Exception as e:
            logger.warning("Could not post to log channel: %s", e)

    # ── /cancelwithdrawal ─────────────────────────────────────────────────────
    @app_commands.command(
        name="cancelwithdrawal",
        description="Cancel a pending withdrawal and get your funds back.",
    )
    @app_commands.describe(withdrawal_id="The withdrawal ID to cancel.")
    async def cancelwithdrawal(
        self, interaction: discord.Interaction, withdrawal_id: int
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        user = interaction.user

        result = await self.bot.wallet_service.cancel_withdrawal(withdrawal_id, user.id)
        if not result["ok"]:
            return await interaction.followup.send(
                embed=error_embed("Cancel Failed", result["error"]), ephemeral=True
            )

        await interaction.followup.send(
            embed=success_embed(
                "Withdrawal Cancelled",
                f"Withdrawal **#{withdrawal_id}** has been cancelled and your funds returned.",
            ),
            ephemeral=True,
        )


async def setup(bot) -> None:
    await bot.add_cog(WalletCog(bot))
