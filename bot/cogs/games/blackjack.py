"""
cogs/games/blackjack.py
Full interactive Blackjack with Hit/Stand/Double Down buttons.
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
    deal_card, card_from_index, hand_value, hand_display,
    casino_embed, fmt_currency,
    GREEN, RED, GOLD,
)

logger = logging.getLogger("casino_bot.games.blackjack")

_PAYOUT = Decimal("2") * (Decimal("1") - Config.HOUSE_EDGE)      # normal win
_BJ_PAYOUT = Decimal("2.5") * (Decimal("1") - Config.HOUSE_EDGE)  # blackjack 3:2


# ── Active sessions store ─────────────────────────────────────────────────────
# {user_id: BlackjackSession}
_sessions: dict[int, "BlackjackSession"] = {}


class BlackjackSession:
    __slots__ = (
        "user_id", "currency", "bet", "player_hand", "dealer_hand",
        "server_seed", "client_seed", "nonce", "card_index",
        "seed_hash", "doubled",
    )

    def __init__(
        self,
        user_id: int,
        currency: str,
        bet: Decimal,
        server_seed: str,
        client_seed: str,
        nonce: int,
        seed_hash: str,
    ) -> None:
        self.user_id = user_id
        self.currency = currency
        self.bet = bet
        self.server_seed = server_seed
        self.client_seed = client_seed
        self.nonce = nonce
        self.seed_hash = seed_hash
        self.card_index = 0
        self.doubled = False

        # Deal initial hands
        self.player_hand = [self._draw(), self._draw()]
        self.dealer_hand = [self._draw(), self._draw()]

    def _draw(self) -> dict:
        card = card_from_index(deal_card(self.server_seed, self.client_seed, self.nonce, self.card_index))
        self.card_index += 1
        return card

    def player_value(self) -> int:
        return hand_value(self.player_hand)

    def dealer_value(self) -> int:
        return hand_value(self.dealer_hand)

    def is_blackjack(self) -> bool:
        return len(self.player_hand) == 2 and self.player_value() == 21

    def hit(self) -> None:
        self.player_hand.append(self._draw())

    def dealer_play(self) -> None:
        """Dealer hits on soft 16, stands on hard 17+."""
        while self.dealer_value() < 17:
            self.dealer_hand.append(self._draw())

    def resolve(self) -> tuple[str, Decimal]:
        """
        Returns (result, payout).
        result ∈ {'win', 'loss', 'push', 'blackjack'}
        payout = total amount returned to player (0 if loss)
        """
        pv = self.player_value()
        dv = self.dealer_value()

        if pv > 21:
            return "loss", Decimal("0")
        if self.is_blackjack() and dv != 21:
            return "blackjack", (self.bet * _BJ_PAYOUT).quantize(Decimal("1e-8"))
        if dv > 21 or pv > dv:
            return "win", (self.bet * _PAYOUT).quantize(Decimal("1e-8"))
        if pv == dv:
            return "push", self.bet  # return original bet
        return "loss", Decimal("0")


# ── Interactive view ──────────────────────────────────────────────────────────
class BlackjackView(discord.ui.View):
    def __init__(self, session: BlackjackSession, cog: "BlackjackCog") -> None:
        super().__init__(timeout=120)
        self.session = session
        self.cog = cog

    def _make_embed(self, reveal_dealer: bool = False) -> discord.Embed:
        s = self.session
        dealer_display = (
            hand_display(s.dealer_hand)
            if reveal_dealer
            else f"{s.dealer_hand[0]['display']} 🂠"
        )
        dealer_val_str = (
            str(hand_value(s.dealer_hand)) if reveal_dealer else "?"
        )
        pv = s.player_value()
        color = GOLD
        if pv > 21:
            color = RED
        elif pv == 21:
            color = GREEN

        return casino_embed(
            title="🃏 Blackjack",
            color=color,
            fields=[
                {"name": f"Dealer [{dealer_val_str}]", "value": dealer_display, "inline": False},
                {"name": f"You [{pv}]", "value": hand_display(s.player_hand), "inline": False},
                {"name": "💰 Bet", "value": fmt_currency(s.bet, s.currency), "inline": True},
            ],
            footer=f"Nonce: {s.nonce}",
        )

    async def _end_game(self, interaction: discord.Interaction) -> None:
        s = self.session
        s.dealer_play()
        result, payout = s.resolve()

        profit = payout - s.bet
        db = self.cog.db
        house = self.cog.house

        async with db.acquire() as conn:
            async with conn.transaction():
                if payout > 0:
                    await db.credit_balance(s.user_id, s.currency, payout, conn)

                bet_row = await db.record_bet(
                    discord_id=s.user_id,
                    game="blackjack",
                    currency=s.currency,
                    bet_amount=s.bet,
                    payout_amount=payout,
                    result="push" if result == "push" else ("win" if payout > 0 else "loss"),
                    details={
                        "player_hand": hand_display(s.player_hand),
                        "dealer_hand": hand_display(s.dealer_hand),
                        "player_value": s.player_value(),
                        "dealer_value": s.dealer_value(),
                        "blackjack": result == "blackjack",
                        "doubled": s.doubled,
                    },
                    server_seed=s.server_seed,
                    client_seed=s.client_seed,
                    nonce=s.nonce,
                    seed_hash=s.seed_hash,
                    conn=conn,
                )
                bet_id = bet_row["id"]

                if result in ("win", "blackjack"):
                    await house.settle_win(s.user_id, s.currency, payout, profit, bet_id, conn)
                    await db.update_user_stats(s.user_id, s.bet, payout, Decimal("0"), conn)
                elif result == "push":
                    # No house gain/loss, just return bet
                    await db.update_user_stats(s.user_id, s.bet, s.bet, Decimal("0"), conn)
                else:
                    await house.settle_loss(s.user_id, s.currency, s.bet, bet_id, conn)
                    await db.update_user_stats(s.user_id, s.bet, Decimal("0"), s.bet, conn)

        new_balance = await db.get_balance(s.user_id, s.currency)
        _sessions.pop(s.user_id, None)

        result_titles = {
            "win": "🎉 You Win!",
            "blackjack": "🃏 Blackjack! Natural Win!",
            "push": "🤝 Push — Bet Returned",
            "loss": "💸 You Lose",
        }
        colors = {"win": GREEN, "blackjack": GREEN, "push": GOLD, "loss": RED}

        embed = casino_embed(
            title=result_titles.get(result, "Game Over"),
            color=colors.get(result, GOLD),
            fields=[
                {"name": f"Dealer [{s.dealer_value()}]", "value": hand_display(s.dealer_hand), "inline": False},
                {"name": f"You [{s.player_value()}]",    "value": hand_display(s.player_hand),  "inline": False},
                {"name": "💰 Bet",    "value": fmt_currency(s.bet, s.currency),        "inline": True},
                {"name": "💵 Payout", "value": fmt_currency(payout, s.currency),       "inline": True},
                {"name": "📊 Balance","value": fmt_currency(new_balance, s.currency),  "inline": True},
            ],
            footer=f"Bet #{bet_id} | Nonce: {s.nonce}",
        )
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Hit 🂠", style=discord.ButtonStyle.primary)
    async def hit(self, interaction: discord.Interaction, _button):
        if interaction.user.id != self.session.user_id:
            return await interaction.response.defer()
        self.session.hit()
        if self.session.player_value() >= 21:
            await self._end_game(interaction)
        else:
            await interaction.response.edit_message(
                embed=self._make_embed(), view=self
            )

    @discord.ui.button(label="Stand ✋", style=discord.ButtonStyle.secondary)
    async def stand(self, interaction: discord.Interaction, _button):
        if interaction.user.id != self.session.user_id:
            return await interaction.response.defer()
        await self._end_game(interaction)

    @discord.ui.button(label="Double Down ⬆️", style=discord.ButtonStyle.success)
    async def double_down(self, interaction: discord.Interaction, _button):
        if interaction.user.id != self.session.user_id:
            return await interaction.response.defer()
        s = self.session
        if len(s.player_hand) != 2:
            return await interaction.response.send_message(
                "❌ Double down only allowed on the initial two cards.", ephemeral=True
            )
        db = self.cog.db
        bal = await db.get_balance(s.user_id, s.currency)
        if bal < s.bet:
            return await interaction.response.send_message(
                "❌ Insufficient balance to double down.", ephemeral=True
            )
        # Debit additional bet
        await db.debit_balance(s.user_id, s.currency, s.bet)
        s.bet *= 2
        s.doubled = True
        s.hit()
        await self._end_game(interaction)

    async def on_timeout(self) -> None:
        session = _sessions.pop(self.session.user_id, None)
        if session:
            # Refund bet on timeout
            await self.cog.db.credit_balance(
                session.user_id, session.currency, session.bet
            )


class BlackjackCog(commands.Cog, name="Blackjack"):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def db(self):
        return self.bot.db

    @property
    def house(self):
        return self.bot.house_wallet

    @app_commands.command(name="blackjack", description="Play blackjack against the dealer.")
    @app_commands.describe(currency="Currency to bet", amount="Amount to bet")
    @app_commands.choices(currency=[
        app_commands.Choice(name="Bitcoin (BTC)", value="BTC"),
        app_commands.Choice(name="Litecoin (LTC)", value="LTC"),
        app_commands.Choice(name="Solana (SOL)", value="SOL"),
    ])
    @app_commands.checks.cooldown(1, Config.GLOBAL_COOLDOWN_SECONDS, key=lambda i: i.user.id)
    async def blackjack(
        self,
        interaction: discord.Interaction,
        currency: str,
        amount: str,
    ) -> None:
        await interaction.response.defer()
        user = interaction.user

        if await is_banned(self.db, user.id):
            return await interaction.followup.send("🚫 You are banned.", ephemeral=True)

        if user.id in _sessions:
            return await interaction.followup.send(
                "❌ You already have a game in progress. Finish it first.", ephemeral=True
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
        nonce = await self.db.increment_nonce(user.id)

        # Debit bet immediately
        await self.db.debit_balance(user.id, currency, bet)

        session = BlackjackSession(
            user_id=user.id,
            currency=currency,
            bet=bet,
            server_seed=seed_row["server_seed"],
            client_seed=seed_row["client_seed"],
            nonce=nonce,
            seed_hash=seed_row["server_seed_hash"],
        )
        _sessions[user.id] = session

        view = BlackjackView(session, self)

        # Auto-resolve blackjack
        if session.is_blackjack():
            await view._end_game(interaction)
        else:
            await interaction.followup.send(embed=view._make_embed(), view=view)


async def setup(bot) -> None:
    await bot.add_cog(BlackjackCog(bot))
