"""
utils/helpers.py
Shared embed builders, formatters, and Discord UI helpers.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

import discord


# ── Colour constants ──────────────────────────────────────────────────────────
GREEN  = 0x2ECC71
RED    = 0xE74C3C
GOLD   = 0xF1C40F
BLUE   = 0x3498DB
PURPLE = 0x9B59B6
GREY   = 0x95A5A6
BLACK  = 0x2C2F33


# ── Embed builders ────────────────────────────────────────────────────────────
def success_embed(title: str, description: str = "") -> discord.Embed:
    e = discord.Embed(title=f"✅  {title}", description=description, color=GREEN)
    return e


def error_embed(title: str, description: str = "") -> discord.Embed:
    e = discord.Embed(title=f"❌  {title}", description=description, color=RED)
    return e


def info_embed(title: str, description: str = "") -> discord.Embed:
    e = discord.Embed(title=f"ℹ️  {title}", description=description, color=BLUE)
    return e


def casino_embed(
    title: str,
    description: str = "",
    color: int = GOLD,
    fields: list[dict[str, Any]] | None = None,
    footer: str | None = None,
    thumbnail: str | None = None,
) -> discord.Embed:
    e = discord.Embed(title=title, description=description, color=color)
    if fields:
        for f in fields:
            e.add_field(
                name=f.get("name", "\u200b"),
                value=f.get("value", "\u200b"),
                inline=f.get("inline", True),
            )
    if footer:
        e.set_footer(text=footer)
    if thumbnail:
        e.set_thumbnail(url=thumbnail)
    return e


# ── Number formatting ─────────────────────────────────────────────────────────
def fmt(amount: Decimal, precision: int = 8) -> str:
    """Format a Decimal to up to `precision` significant decimal places, stripping trailing zeros."""
    formatted = f"{amount:.{precision}f}".rstrip("0").rstrip(".")
    return formatted


def fmt_currency(amount: Decimal, currency: str) -> str:
    return f"**{fmt(amount)}** {currency}"


def pct(value: Decimal) -> str:
    return f"{value:.2f}%"


# ── Transaction display helpers ───────────────────────────────────────────────
def tx_status_emoji(status: str) -> str:
    return {
        "pending":   "🕐",
        "confirmed": "✅",
        "credited":  "💰",
        "failed":    "❌",
        "approved":  "✅",
        "sent":      "📤",
        "cancelled": "🚫",
    }.get(status, "❓")


def game_result_emoji(result: str) -> str:
    return {"win": "🎉", "loss": "💸", "push": "🤝"}.get(result, "❓")


# ── Pagination view ───────────────────────────────────────────────────────────
class PaginationView(discord.ui.View):
    """Generic paginator for embed lists."""

    def __init__(self, pages: list[discord.Embed], author_id: int) -> None:
        super().__init__(timeout=120)
        self.pages = pages
        self.author_id = author_id
        self.current = 0
        self._update_buttons()

    def _update_buttons(self) -> None:
        self.prev_btn.disabled = self.current == 0
        self.next_btn.disabled = self.current == len(self.pages) - 1

    async def _update(self, interaction: discord.Interaction) -> None:
        self._update_buttons()
        await interaction.response.edit_message(
            embed=self.pages[self.current], view=self
        )

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev_btn(self, interaction: discord.Interaction, _button):
        if interaction.user.id != self.author_id:
            return await interaction.response.defer()
        self.current -= 1
        await self._update(interaction)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next_btn(self, interaction: discord.Interaction, _button):
        if interaction.user.id != self.author_id:
            return await interaction.response.defer()
        self.current += 1
        await self._update(interaction)


# ── Confirmation view ─────────────────────────────────────────────────────────
class ConfirmView(discord.ui.View):
    def __init__(self, author_id: int, timeout: float = 30) -> None:
        super().__init__(timeout=timeout)
        self.author_id = author_id
        self.confirmed: bool | None = None

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, _button):
        if interaction.user.id != self.author_id:
            return await interaction.response.defer()
        self.confirmed = True
        self.stop()
        await interaction.response.edit_message(
            content="✅ Confirmed.", view=None
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _button):
        if interaction.user.id != self.author_id:
            return await interaction.response.defer()
        self.confirmed = False
        self.stop()
        await interaction.response.edit_message(
            content="🚫 Cancelled.", view=None
        )


# ── Chunk helper for large text ───────────────────────────────────────────────
def chunk_list(lst: list, size: int) -> list[list]:
    return [lst[i : i + size] for i in range(0, len(lst), size)]
