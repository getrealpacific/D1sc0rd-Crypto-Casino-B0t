"""
cogs/admin.py
Admin Panel — restricted to users with ADMIN_ROLE_ID or server administrator permission.

Commands:
  /admin balance       — view any user's balance
  /admin creditbalance — manually credit a user
  /admin debitbalance  — manually debit a user
  /admin ban           — ban a user
  /admin unban         — unban a user
  /admin withdrawals   — list pending withdrawals
  /admin approvewd     — approve a withdrawal
  /admin walletset     — set a house wallet address
  /admin housestats    — view house wallet stats
  /admin auditlog      — view recent audit entries
  /admin setconfig     — set a bot config value
  /admin topup         — move profit → payout wallet
  /admin reload        — reload a cog
"""
from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation

import discord
from discord import app_commands
from discord.ext import commands

from config import Config
from utils import (
    casino_embed, error_embed, success_embed, info_embed,
    fmt, fmt_currency, tx_status_emoji, PaginationView, chunk_list,
    is_admin, GREEN, RED, GOLD, BLUE, PURPLE,
)

logger = logging.getLogger("casino_bot.admin")

# ── Admin check ───────────────────────────────────────────────────────────────
def admin_check(interaction: discord.Interaction) -> bool:
    return is_admin(interaction, Config.ADMIN_ROLE_ID)


class AdminCog(commands.Cog, name="Admin"):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def db(self):
        return self.bot.db

    @property
    def house(self):
        return self.bot.house_wallet

    # ── Group ────────────────────────────────────────────────────────────────
    admin_group = app_commands.Group(
        name="admin",
        description="Admin panel commands.",
        default_permissions=discord.Permissions(administrator=True),
    )

    # ── /admin balance ────────────────────────────────────────────────────────
    @admin_group.command(name="balance", description="View a user's balance.")
    @app_commands.describe(user="Discord user to look up")
    async def admin_balance(
        self, interaction: discord.Interaction, user: discord.Member
    ) -> None:
        if not admin_check(interaction):
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)

        balances = await self.db.get_all_balances(user.id)
        user_row = await self.db.get_user(user.id)
        if not user_row:
            return await interaction.followup.send(
                embed=info_embed("Not Found", "User has not registered yet."), ephemeral=True
            )

        fields = [
            {"name": f"💰 {c}", "value": fmt(balances.get(c, Decimal("0"))), "inline": True}
            for c in Config.SUPPORTED_COINS
        ]
        fields += [
            {"name": "🚫 Banned",         "value": str(user_row["is_banned"]),       "inline": True},
            {"name": "📊 Total Wagered",   "value": fmt(user_row["total_wagered"]),   "inline": True},
            {"name": "🏆 Total Won",       "value": fmt(user_row["total_won"]),       "inline": True},
            {"name": "💸 Total Lost",      "value": fmt(user_row["total_lost"]),      "inline": True},
            {"name": "📥 Total Deposited", "value": fmt(user_row["total_deposited"]), "inline": True},
            {"name": "📤 Total Withdrawn", "value": fmt(user_row["total_withdrawn"]), "inline": True},
        ]
        embed = casino_embed(
            title=f"🔍 Admin — {user.display_name}",
            color=BLUE,
            fields=fields,
            thumbnail=user.display_avatar.url,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /admin creditbalance ──────────────────────────────────────────────────
    @admin_group.command(name="creditbalance", description="Manually credit a user's balance.")
    @app_commands.describe(user="Target user", currency="Currency", amount="Amount to credit", reason="Reason for credit")
    @app_commands.choices(currency=[
        app_commands.Choice(name="BTC", value="BTC"),
        app_commands.Choice(name="LTC", value="LTC"),
        app_commands.Choice(name="SOL", value="SOL"),
    ])
    async def admin_credit(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        currency: str,
        amount: str,
        reason: str = "Admin credit",
    ) -> None:
        if not admin_check(interaction):
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)

        try:
            amt = Decimal(amount)
            if amt <= 0:
                raise ValueError
        except (InvalidOperation, ValueError):
            return await interaction.followup.send("❌ Invalid amount.", ephemeral=True)

        await self.db.get_or_create_user(user.id, str(user))
        await self.db.credit_balance(user.id, currency, amt)
        await self.db.audit(
            "admin_credit", actor_id=interaction.user.id, target_id=user.id,
            details={"currency": currency, "amount": str(amt), "reason": reason},
        )
        await interaction.followup.send(
            embed=success_embed(
                "Balance Credited",
                f"Credited **{fmt(amt)} {currency}** to {user.mention}.\nReason: {reason}",
            ),
            ephemeral=True,
        )
        logger.info(
            "Admin %d credited %s %s to user %d. Reason: %s",
            interaction.user.id, amt, currency, user.id, reason,
        )

    # ── /admin debitbalance ───────────────────────────────────────────────────
    @admin_group.command(name="debitbalance", description="Manually debit a user's balance.")
    @app_commands.describe(user="Target user", currency="Currency", amount="Amount to debit", reason="Reason")
    @app_commands.choices(currency=[
        app_commands.Choice(name="BTC", value="BTC"),
        app_commands.Choice(name="LTC", value="LTC"),
        app_commands.Choice(name="SOL", value="SOL"),
    ])
    async def admin_debit(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        currency: str,
        amount: str,
        reason: str = "Admin debit",
    ) -> None:
        if not admin_check(interaction):
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)

        try:
            amt = Decimal(amount)
        except Exception:
            return await interaction.followup.send("❌ Invalid amount.", ephemeral=True)

        try:
            await self.db.debit_balance(user.id, currency, amt)
        except ValueError as e:
            return await interaction.followup.send(f"❌ {e}", ephemeral=True)

        await self.db.audit(
            "admin_debit", actor_id=interaction.user.id, target_id=user.id,
            details={"currency": currency, "amount": str(amt), "reason": reason},
        )
        await interaction.followup.send(
            embed=success_embed(
                "Balance Debited",
                f"Debited **{fmt(amt)} {currency}** from {user.mention}.\nReason: {reason}",
            ),
            ephemeral=True,
        )

    # ── /admin ban ────────────────────────────────────────────────────────────
    @admin_group.command(name="ban", description="Ban a user from the casino.")
    @app_commands.describe(user="User to ban", reason="Reason for ban")
    async def admin_ban(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        reason: str = "Violation of casino rules",
    ) -> None:
        if not admin_check(interaction):
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)

        await self.db.ban_user(user.id, reason)
        await self.db.audit(
            "user_banned", actor_id=interaction.user.id, target_id=user.id,
            details={"reason": reason},
        )
        await interaction.followup.send(
            embed=success_embed("User Banned", f"{user.mention} banned.\nReason: {reason}"),
            ephemeral=True,
        )

    # ── /admin unban ──────────────────────────────────────────────────────────
    @admin_group.command(name="unban", description="Unban a user.")
    @app_commands.describe(user="User to unban")
    async def admin_unban(
        self, interaction: discord.Interaction, user: discord.Member
    ) -> None:
        if not admin_check(interaction):
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        await self.db.unban_user(user.id)
        await self.db.audit("user_unbanned", actor_id=interaction.user.id, target_id=user.id)
        await interaction.response.send_message(
            embed=success_embed("User Unbanned", f"{user.mention} has been unbanned."),
            ephemeral=True,
        )

    # ── /admin withdrawals ────────────────────────────────────────────────────
    @admin_group.command(name="withdrawals", description="List all pending withdrawals.")
    async def admin_withdrawals(self, interaction: discord.Interaction) -> None:
        if not admin_check(interaction):
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)

        rows = await self.db.get_pending_withdrawals()
        if not rows:
            return await interaction.followup.send(
                embed=info_embed("No Pending Withdrawals", "Queue is empty."), ephemeral=True
            )

        pages = []
        for chunk in chunk_list(list(rows), 5):
            lines = []
            for w in chunk:
                lines.append(
                    f"**#{w['id']}** | {w['currency']} **{fmt(w['amount'])}** → "
                    f"`{w['to_address'][:20]}…`\n"
                    f"  User: `{w['discord_id']}` | {w['requested_at'].strftime('%m/%d %H:%M')}"
                )
            embed = casino_embed(
                title=f"📤 Pending Withdrawals ({len(rows)})",
                description="\n\n".join(lines),
                color=GOLD,
                footer="Use /admin approvewd <id> to approve.",
            )
            pages.append(embed)

        if len(pages) == 1:
            await interaction.followup.send(embed=pages[0], ephemeral=True)
        else:
            view = PaginationView(pages, interaction.user.id)
            await interaction.followup.send(embed=pages[0], view=view, ephemeral=True)

    # ── /admin approvewd ──────────────────────────────────────────────────────
    @admin_group.command(name="approvewd", description="Approve a withdrawal request.")
    @app_commands.describe(withdrawal_id="Withdrawal ID to approve", txid="Optional on-chain txid")
    async def admin_approvewd(
        self,
        interaction: discord.Interaction,
        withdrawal_id: int,
        txid: str | None = None,
    ) -> None:
        if not admin_check(interaction):
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)

        result = await self.bot.wallet_service.approve_withdrawal(
            withdrawal_id, interaction.user.id
        )
        if not result["ok"]:
            return await interaction.followup.send(
                embed=error_embed("Approval Failed", result["error"]), ephemeral=True
            )

        wd = result["withdrawal"]
        await interaction.followup.send(
            embed=success_embed(
                "Withdrawal Approved",
                f"Withdrawal **#{withdrawal_id}** approved.\n"
                f"Amount: **{fmt(wd['amount'])} {wd['currency']}**\n"
                f"To: `{wd['to_address']}`\n"
                f"Status: `{wd['status'].upper()}`",
            ),
            ephemeral=True,
        )

    # ── /admin walletset ──────────────────────────────────────────────────────
    @admin_group.command(name="walletset", description="Set a house wallet external address.")
    @app_commands.describe(
        wallet_type="Which house wallet to configure",
        currency="Currency",
        address="External blockchain address",
    )
    @app_commands.choices(
        wallet_type=[
            app_commands.Choice(name="Profit",  value="profit"),
            app_commands.Choice(name="Reserve", value="reserve"),
            app_commands.Choice(name="Payout",  value="payout"),
            app_commands.Choice(name="Loss",    value="loss"),
        ],
        currency=[
            app_commands.Choice(name="BTC", value="BTC"),
            app_commands.Choice(name="LTC", value="LTC"),
            app_commands.Choice(name="SOL", value="SOL"),
        ],
    )
    async def admin_walletset(
        self,
        interaction: discord.Interaction,
        wallet_type: str,
        currency: str,
        address: str,
    ) -> None:
        if not admin_check(interaction):
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)

        await self.db.set_house_wallet_address(wallet_type, currency, address)
        await self.db.audit(
            "house_wallet_address_set", actor_id=interaction.user.id,
            details={"wallet_type": wallet_type, "currency": currency, "address": address},
        )
        await interaction.followup.send(
            embed=success_embed(
                "Wallet Address Updated",
                f"**{wallet_type.title()} {currency}** wallet address set to:\n`{address}`",
            ),
            ephemeral=True,
        )

    # ── /admin housestats ─────────────────────────────────────────────────────
    @admin_group.command(name="housestats", description="View house wallet balances and profit stats.")
    @app_commands.describe(currency="Currency to show stats for")
    @app_commands.choices(currency=[
        app_commands.Choice(name="BTC", value="BTC"),
        app_commands.Choice(name="LTC", value="LTC"),
        app_commands.Choice(name="SOL", value="SOL"),
    ])
    async def admin_housestats(
        self, interaction: discord.Interaction, currency: str = "BTC"
    ) -> None:
        if not admin_check(interaction):
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)

        stats = await self.house.get_stats(currency)
        wallets = stats["wallets"]

        fields = []
        for wtype, data in wallets.items():
            fields.append({
                "name": f"🏦 {wtype.title()}",
                "value": f"Balance: **{fmt(data['balance'])}**\nAddr: `{(data['address'] or 'Not set')[:20]}`",
                "inline": True,
            })
        fields += [
            {"name": "📊 Total Bets Volume", "value": fmt(stats["total_bets_volume"]), "inline": True},
            {"name": "💵 Total Payouts",     "value": fmt(stats["total_payouts"]),     "inline": True},
            {"name": "💹 Net Profit",        "value": fmt(stats["net_profit"]),        "inline": True},
        ]

        embed = casino_embed(
            title=f"🏦 House Wallet Stats — {currency}",
            color=GOLD,
            fields=fields,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /admin auditlog ───────────────────────────────────────────────────────
    @admin_group.command(name="auditlog", description="View recent audit log entries.")
    @app_commands.describe(limit="Number of entries to show (max 50)")
    async def admin_auditlog(
        self, interaction: discord.Interaction, limit: app_commands.Range[int, 1, 50] = 20
    ) -> None:
        if not admin_check(interaction):
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)

        rows = await self.db.get_audit_logs(limit=limit)
        if not rows:
            return await interaction.followup.send(
                embed=info_embed("Audit Log", "No entries found."), ephemeral=True
            )

        pages = []
        for chunk in chunk_list(list(rows), 5):
            lines = []
            for entry in chunk:
                actor = f"`{entry['actor_id']}`" if entry["actor_id"] else "System"
                target = f"→ `{entry['target_id']}`" if entry["target_id"] else ""
                lines.append(
                    f"**{entry['action']}** | {actor} {target}\n"
                    f"  {entry['created_at'].strftime('%m/%d %H:%M:%S')}"
                )
            embed = casino_embed(
                title="📋 Audit Log",
                description="\n\n".join(lines),
                color=PURPLE,
            )
            pages.append(embed)

        if len(pages) == 1:
            await interaction.followup.send(embed=pages[0], ephemeral=True)
        else:
            view = PaginationView(pages, interaction.user.id)
            await interaction.followup.send(embed=pages[0], view=view, ephemeral=True)

    # ── /admin setconfig ──────────────────────────────────────────────────────
    @admin_group.command(name="setconfig", description="Set a runtime bot config value.")
    @app_commands.describe(key="Config key", value="New value")
    async def admin_setconfig(
        self, interaction: discord.Interaction, key: str, value: str
    ) -> None:
        if not admin_check(interaction):
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        await self.db.set_config(key, value, interaction.user.id)
        await self.db.audit(
            "config_updated", actor_id=interaction.user.id,
            details={"key": key, "value": value},
        )
        await interaction.response.send_message(
            embed=success_embed("Config Updated", f"`{key}` = `{value}`"),
            ephemeral=True,
        )

    # ── /admin topup ──────────────────────────────────────────────────────────
    @admin_group.command(
        name="topup",
        description="Move half of profit wallet balance into payout wallet.",
    )
    @app_commands.describe(currency="Currency to top up")
    @app_commands.choices(currency=[
        app_commands.Choice(name="BTC", value="BTC"),
        app_commands.Choice(name="LTC", value="LTC"),
        app_commands.Choice(name="SOL", value="SOL"),
    ])
    async def admin_topup(
        self, interaction: discord.Interaction, currency: str
    ) -> None:
        if not admin_check(interaction):
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        await self.house.top_up_payout_from_profit(currency)
        await interaction.followup.send(
            embed=success_embed(
                "Payout Wallet Topped Up",
                f"Moved 50% of {currency} profit into the payout wallet.",
            ),
            ephemeral=True,
        )

    # ── /admin reload ─────────────────────────────────────────────────────────
    @admin_group.command(name="reload", description="Reload a bot cog (hot reload).")
    @app_commands.describe(cog="Cog module path to reload (e.g. cogs.games.dice)")
    async def admin_reload(self, interaction: discord.Interaction, cog: str) -> None:
        if not admin_check(interaction):
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        try:
            await self.bot.reload_extension(cog)
            await interaction.followup.send(
                embed=success_embed("Cog Reloaded", f"`{cog}` reloaded successfully."),
                ephemeral=True,
            )
        except Exception as e:
            await interaction.followup.send(
                embed=error_embed("Reload Failed", str(e)), ephemeral=True
            )

    # ── Register the group ────────────────────────────────────────────────────
    async def cog_load(self) -> None:
        self.bot.tree.add_command(self.admin_group)

    async def cog_unload(self) -> None:
        self.bot.tree.remove_command(self.admin_group.name)


async def setup(bot) -> None:
    await bot.add_cog(AdminCog(bot))
