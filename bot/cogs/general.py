"""
cogs/general.py
General user commands:
  /balance  /deposit  /history  /verify  /seed  /referral  /leaderboard  /stats
"""
from __future__ import annotations

import logging
from decimal import Decimal

import discord
from discord import app_commands
from discord.ext import commands

from config import Config
from utils import (
    is_banned, casino_embed, error_embed, info_embed, success_embed,
    fmt, fmt_currency, tx_status_emoji, game_result_emoji,
    PaginationView, chunk_list, GREEN, GOLD, BLUE, PURPLE, RED,
    get_verification_info, generate_server_seed, hash_server_seed,
)

logger = logging.getLogger("casino_bot.general")


class GeneralCog(commands.Cog, name="General"):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def db(self):
        return self.bot.db

    # ── /balance ──────────────────────────────────────────────────────────────
    @app_commands.command(name="balance", description="View your crypto balances.")
    async def balance(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        user = interaction.user
        await self.bot.wallet_service.ensure_user(user.id, str(user))

        if await is_banned(self.db, user.id):
            return await interaction.followup.send("🚫 You are banned.", ephemeral=True)

        balances = await self.db.get_all_balances(user.id)
        user_row = await self.db.get_user(user.id)

        fields = []
        for coin in Config.SUPPORTED_COINS:
            bal = balances.get(coin, Decimal("0"))
            fields.append({"name": f"💰 {coin}", "value": fmt(bal), "inline": True})

        fields += [
            {"name": "📊 Total Wagered", "value": fmt(user_row["total_wagered"]) if user_row else "0", "inline": True},
            {"name": "🏆 Total Won",     "value": fmt(user_row["total_won"])     if user_row else "0", "inline": True},
            {"name": "💸 Total Lost",    "value": fmt(user_row["total_lost"])    if user_row else "0", "inline": True},
        ]

        embed = casino_embed(
            title=f"💼 Balances — {user.display_name}",
            color=GOLD,
            fields=fields,
            thumbnail=user.display_avatar.url,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /deposit ──────────────────────────────────────────────────────────────
    @app_commands.command(name="deposit", description="Get your crypto deposit address.")
    @app_commands.describe(currency="Which coin to deposit")
    @app_commands.choices(currency=[
        app_commands.Choice(name="Bitcoin (BTC)", value="BTC"),
        app_commands.Choice(name="Litecoin (LTC)", value="LTC"),
        app_commands.Choice(name="Solana (SOL)", value="SOL"),
    ])
    async def deposit(self, interaction: discord.Interaction, currency: str) -> None:
        await interaction.response.defer(ephemeral=True)
        user = interaction.user
        await self.bot.wallet_service.ensure_user(user.id, str(user))

        if await is_banned(self.db, user.id):
            return await interaction.followup.send("🚫 You are banned.", ephemeral=True)

        address = await self.bot.wallet_service.get_or_create_deposit_address(
            user.id, currency
        )
        min_conf = {
            "BTC": Config.BTC_CONFIRMATIONS,
            "LTC": Config.LTC_CONFIRMATIONS,
            "SOL": Config.SOL_CONFIRMATIONS,
        }.get(currency, 1)

        embed = casino_embed(
            title=f"📥 {currency} Deposit Address",
            description=(
                f"Send **{currency}** to the address below.\n"
                f"Your balance will be credited after **{min_conf}** confirmation(s).\n\n"
                f"```\n{address}\n```"
            ),
            color=BLUE,
            fields=[
                {"name": "⚠️ Important", "value": (
                    "• Only send **" + currency + "** to this address.\n"
                    "• Minimum deposit: **" + fmt(Config.MIN_BET) + "** " + currency + "\n"
                    "• Deposits auto-credited after confirmations."
                ), "inline": False},
            ],
            footer="This address is unique to your account.",
        )
        await interaction.followup.send(embed=embed, ephemeral=True)
        await self.db.audit("deposit_address_viewed", actor_id=user.id,
                            details={"currency": currency, "address": address})

    # ── /history ──────────────────────────────────────────────────────────────
    @app_commands.command(name="history", description="View your recent bets and transactions.")
    @app_commands.describe(
        page_type="What history to view",
        game="Filter by game (for bets history)",
    )
    @app_commands.choices(
        page_type=[
            app_commands.Choice(name="🎮 Bets",         value="bets"),
            app_commands.Choice(name="📥 Deposits",      value="deposits"),
            app_commands.Choice(name="📤 Withdrawals",   value="withdrawals"),
        ],
        game=[
            app_commands.Choice(name="All Games",  value="all"),
            app_commands.Choice(name="Dice",       value="dice"),
            app_commands.Choice(name="Coinflip",   value="coinflip"),
            app_commands.Choice(name="Blackjack",  value="blackjack"),
            app_commands.Choice(name="Roulette",   value="roulette"),
        ],
    )
    async def history(
        self,
        interaction: discord.Interaction,
        page_type: str = "bets",
        game: str = "all",
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        user = interaction.user
        await self.bot.wallet_service.ensure_user(user.id, str(user))

        if page_type == "bets":
            rows = await self.db.get_user_bets(
                user.id, limit=50, game=game if game != "all" else None
            )
            if not rows:
                return await interaction.followup.send(
                    embed=info_embed("No Bets Found", "You haven't placed any bets yet."),
                    ephemeral=True,
                )
            # Build pages of 5 bets each
            pages = []
            for chunk in chunk_list(list(rows), 5):
                desc_lines = []
                for b in chunk:
                    emoji = game_result_emoji(b["result"])
                    profit = b["profit"]
                    profit_str = f"+{fmt(profit)}" if profit >= 0 else fmt(profit)
                    desc_lines.append(
                        f"{emoji} **#{b['id']}** {b['game'].title()} | "
                        f"{b['currency']} {fmt(b['bet_amount'])} → {profit_str} | "
                        f"{b['created_at'].strftime('%m/%d %H:%M')}"
                    )
                embed = casino_embed(
                    title="🎮 Bet History",
                    description="\n".join(desc_lines),
                    color=PURPLE,
                )
                pages.append(embed)
            view = PaginationView(pages, user.id)
            await interaction.followup.send(embed=pages[0], view=view, ephemeral=True)

        elif page_type == "deposits":
            rows = await self.db.get_user_deposits(user.id, limit=20)
            if not rows:
                return await interaction.followup.send(
                    embed=info_embed("No Deposits", "You have no deposit history yet."),
                    ephemeral=True,
                )
            pages = []
            for chunk in chunk_list(list(rows), 5):
                lines = []
                for d in chunk:
                    st = tx_status_emoji(d["status"])
                    lines.append(
                        f"{st} **{d['currency']}** {fmt(d['amount'])} | "
                        f"{d['status'].upper()} | "
                        f"`{d['txid'][:12]}…` | "
                        f"{d['created_at'].strftime('%m/%d %H:%M')}"
                    )
                embed = casino_embed(
                    title="📥 Deposit History",
                    description="\n".join(lines),
                    color=BLUE,
                )
                pages.append(embed)
            view = PaginationView(pages, user.id)
            await interaction.followup.send(embed=pages[0], view=view, ephemeral=True)

        elif page_type == "withdrawals":
            rows = await self.db.get_user_withdrawals(user.id, limit=20)
            if not rows:
                return await interaction.followup.send(
                    embed=info_embed("No Withdrawals", "You have no withdrawal history yet."),
                    ephemeral=True,
                )
            pages = []
            for chunk in chunk_list(list(rows), 5):
                lines = []
                for w in chunk:
                    st = tx_status_emoji(w["status"])
                    lines.append(
                        f"{st} **{w['currency']}** {fmt(w['amount'])} → "
                        f"`{w['to_address'][:14]}…` | "
                        f"{w['status'].upper()} | "
                        f"{w['requested_at'].strftime('%m/%d %H:%M')}"
                    )
                embed = casino_embed(
                    title="📤 Withdrawal History",
                    description="\n".join(lines),
                    color=GOLD,
                )
                pages.append(embed)
            view = PaginationView(pages, user.id)
            await interaction.followup.send(embed=pages[0], view=view, ephemeral=True)

    # ── /seed ─────────────────────────────────────────────────────────────────
    @app_commands.command(name="seed", description="Manage your provably fair seeds.")
    @app_commands.describe(action="View your seed info or rotate to a new pair.")
    @app_commands.choices(action=[
        app_commands.Choice(name="📋 View Current Seed",  value="view"),
        app_commands.Choice(name="🔄 Rotate Seeds",       value="rotate"),
        app_commands.Choice(name="✏️ Set Client Seed",    value="set_client"),
    ])
    async def seed(
        self,
        interaction: discord.Interaction,
        action: str = "view",
        client_seed: str | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        user = interaction.user
        await self.bot.wallet_service.ensure_user(user.id, str(user))

        if action == "view":
            row = await self.db.get_active_seed(user.id)
            if not row:
                return await interaction.followup.send("No seed found.", ephemeral=True)
            embed = casino_embed(
                title="🔑 Provably Fair Seeds",
                color=PURPLE,
                fields=[
                    {"name": "🔒 Server Seed Hash",
                     "value": f"```{row['server_seed_hash']}```", "inline": False},
                    {"name": "🔑 Client Seed",
                     "value": f"```{row['client_seed']}```", "inline": False},
                    {"name": "🔢 Nonce", "value": str(row["nonce"]), "inline": True},
                    {"name": "📅 Created",
                     "value": row["created_at"].strftime("%Y-%m-%d %H:%M UTC"), "inline": True},
                ],
                footer="Rotate seeds to reveal the server seed and get a new pair.",
            )
            await interaction.followup.send(embed=embed, ephemeral=True)

        elif action == "rotate":
            old_row = await self.db.get_active_seed(user.id)
            new_ss = generate_server_seed()
            new_hash = hash_server_seed(new_ss)
            await self.db.rotate_seeds(user.id, new_ss, new_hash)
            embed = casino_embed(
                title="🔄 Seeds Rotated",
                color=GREEN,
                fields=[
                    {"name": "🔓 Previous Server Seed (now revealed)",
                     "value": f"```{old_row['server_seed']}```", "inline": False},
                    {"name": "🔒 New Server Seed Hash",
                     "value": f"```{new_hash}```", "inline": False},
                ],
                footer="Use /verify to check any past bet's fairness.",
            )
            await interaction.followup.send(embed=embed, ephemeral=True)

        elif action == "set_client":
            if not client_seed or len(client_seed) < 8:
                return await interaction.followup.send(
                    "❌ Please provide a client seed of at least 8 characters.\n"
                    "Usage: `/seed action:Set Client Seed client_seed:myseed123`",
                    ephemeral=True,
                )
            await self.db.update_client_seed(user.id, client_seed)
            await interaction.followup.send(
                embed=success_embed("Client Seed Updated", f"New client seed: `{client_seed}`"),
                ephemeral=True,
            )

    # ── /verify ───────────────────────────────────────────────────────────────
    @app_commands.command(name="verify", description="Verify a past bet's fairness.")
    @app_commands.describe(bet_id="The bet ID to verify (from /history)")
    async def verify(self, interaction: discord.Interaction, bet_id: int) -> None:
        await interaction.response.defer(ephemeral=True)
        bet = await self.db.get_bet_by_id(bet_id)
        if not bet:
            return await interaction.followup.send("❌ Bet not found.", ephemeral=True)
        if bet["discord_id"] != interaction.user.id:
            return await interaction.followup.send(
                "❌ You can only verify your own bets.", ephemeral=True
            )

        info = get_verification_info(
            bet["server_seed"], bet["client_seed"], bet["nonce"], bet["hash"]
        )
        verified_str = "✅ VERIFIED" if info["verified"] else "❌ MISMATCH"

        embed = casino_embed(
            title=f"🔍 Bet #{bet_id} Verification",
            color=GREEN if info["verified"] else RED,
            fields=[
                {"name": "Game",             "value": bet["game"].title(),          "inline": True},
                {"name": "Result",           "value": bet["result"].upper(),        "inline": True},
                {"name": "Verification",     "value": verified_str,                 "inline": True},
                {"name": "Server Seed",      "value": f"```{bet['server_seed']}```","inline": False},
                {"name": "Server Seed Hash", "value": f"```{bet['hash']}```",       "inline": False},
                {"name": "Client Seed",      "value": f"```{bet['client_seed']}```","inline": True},
                {"name": "Nonce",            "value": str(bet["nonce"]),             "inline": True},
                {"name": "HMAC Result",      "value": f"`{info['hmac_value'][:32]}…`","inline": False},
            ],
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /referral ─────────────────────────────────────────────────────────────
    @app_commands.command(name="referral", description="View or use a referral code.")
    @app_commands.describe(code="Enter a referral code to claim a bonus (optional).")
    async def referral(
        self, interaction: discord.Interaction, code: str | None = None
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        user = interaction.user
        await self.bot.wallet_service.ensure_user(user.id, str(user))

        if code:
            # Claim a referral code
            user_row = await self.db.get_user(user.id)
            if user_row and user_row["referrer_id"]:
                return await interaction.followup.send(
                    "❌ You've already used a referral code.", ephemeral=True
                )
            referrer = await self.db.get_user_by_referral_code(code.strip())
            if not referrer:
                return await interaction.followup.send(
                    "❌ Invalid referral code.", ephemeral=True
                )
            if referrer["discord_id"] == user.id:
                return await interaction.followup.send(
                    "❌ You cannot use your own referral code.", ephemeral=True
                )
            set_ok = await self.db.set_referrer(user.id, referrer["discord_id"])
            if not set_ok:
                return await interaction.followup.send(
                    "❌ Could not apply referral.", ephemeral=True
                )
            # Grant referrer a small bonus (in BTC by default)
            bonus_pct = Config.REFERRAL_BONUS_PERCENT / Decimal("100")
            # Fixed referral bonus of 0.00005 BTC for now
            bonus = Decimal("0.00005")
            await self.db.credit_balance(referrer["discord_id"], "BTC", bonus)
            await self.bot.house_wallet.on_referral_bonus(
                referrer["discord_id"], user.id, "BTC", bonus
            )
            await self.db.create_referral_record(
                referrer["discord_id"], user.id, "BTC", bonus
            )
            embed = success_embed(
                "Referral Applied! 🎉",
                f"You were referred by **{referrer['username']}**.\n"
                f"They received a **{fmt(bonus)} BTC** bonus!",
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            # Show own referral info
            my_code = await self.db.get_referral_code(user.id)
            stats = await self.db.get_referral_stats(user.id)
            total_bonus = sum(r["bonus_amount"] for r in stats)
            embed = casino_embed(
                title="👥 Your Referral Info",
                color=GOLD,
                fields=[
                    {"name": "🔑 Your Code",       "value": f"`{my_code}`",     "inline": True},
                    {"name": "👤 Total Referrals", "value": str(len(stats)),    "inline": True},
                    {"name": "💰 Total Earned",    "value": f"{fmt(total_bonus)} BTC", "inline": True},
                    {"name": "📢 Share this",
                     "value": f"Tell friends to use `/referral code:{my_code}` when they join!",
                     "inline": False},
                ],
            )
            await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /leaderboard ──────────────────────────────────────────────────────────
    @app_commands.command(name="leaderboard", description="Top players by total wagered.")
    async def leaderboard(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        rows = await self.db.get_leaderboard(limit=10)
        if not rows:
            return await interaction.followup.send(
                embed=info_embed("Leaderboard Empty", "No players yet.")
            )

        medals = ["🥇", "🥈", "🥉"] + ["🏅"] * 10
        lines = []
        for i, row in enumerate(rows):
            lines.append(
                f"{medals[i]} **{row['username']}** — "
                f"Wagered: `{fmt(row['total_wagered'])}` | "
                f"Won: `{fmt(row['total_won'])}`"
            )

        embed = casino_embed(
            title="🏆 Casino Leaderboard",
            description="\n".join(lines),
            color=GOLD,
            footer="Ranked by total wagered across all currencies.",
        )
        await interaction.followup.send(embed=embed)

    # ── /stats ────────────────────────────────────────────────────────────────
    @app_commands.command(name="stats", description="View your personal gambling statistics.")
    async def stats(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        user = interaction.user
        await self.bot.wallet_service.ensure_user(user.id, str(user))
        row = await self.db.get_user(user.id)
        if not row:
            return await interaction.followup.send("No stats found.", ephemeral=True)

        wagered = row["total_wagered"]
        won = row["total_won"]
        lost = row["total_lost"]
        net = won - wagered  # can be negative
        win_rate = (won / wagered * 100) if wagered > 0 else Decimal("0")

        embed = casino_embed(
            title=f"📊 Stats — {user.display_name}",
            color=BLUE,
            fields=[
                {"name": "📈 Total Wagered",  "value": fmt(wagered),                  "inline": True},
                {"name": "🏆 Total Won",      "value": fmt(won),                      "inline": True},
                {"name": "💸 Total Lost",     "value": fmt(lost),                     "inline": True},
                {"name": "💹 Net P&L",        "value": fmt(net),                      "inline": True},
                {"name": "🎯 Win Rate",       "value": f"{win_rate:.1f}%",            "inline": True},
                {"name": "📥 Deposited",
                 "value": fmt(row["total_deposited"]),  "inline": True},
                {"name": "📤 Withdrawn",
                 "value": fmt(row["total_withdrawn"]),  "inline": True},
                {"name": "📅 Member Since",
                 "value": row["created_at"].strftime("%Y-%m-%d"), "inline": True},
            ],
            thumbnail=user.display_avatar.url,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(GeneralCog(bot))
