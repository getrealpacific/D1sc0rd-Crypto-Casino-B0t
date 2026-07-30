"""
Discord Crypto Casino Bot — main.py
Entry point: initialises the bot, database pool, and loads all cogs.
"""
import asyncio
import logging
import sys
from pathlib import Path

import discord
from discord.ext import commands
from dotenv import load_dotenv

# ── project imports ──────────────────────────────────────────────────────────
from config import Config
from database.models import Database
from services.house_wallet import HouseWalletManager
from services.wallet_service import WalletService
from services.crypto_service import CryptoMonitorService

load_dotenv()

# ── logging setup ─────────────────────────────────────────────────────────────
Path("logs").mkdir(exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler("logs/bot.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("casino_bot")

# ── cogs to load ──────────────────────────────────────────────────────────────
COGS = [
    "cogs.general",
    "cogs.wallet",
    "cogs.admin",
    "cogs.games.dice",
    "cogs.games.coinflip",
    "cogs.games.blackjack",
    "cogs.games.roulette",
]


# ── bot class ─────────────────────────────────────────────────────────────────
class CasinoBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True

        super().__init__(
            command_prefix=commands.when_mentioned_or("!"),
            intents=intents,
            application_id=Config.APPLICATION_ID,
            help_command=None,
        )

        # Services — attached after setup_hook initialises the DB
        self.db: Database | None = None
        self.house_wallet: HouseWalletManager | None = None
        self.wallet_service: WalletService | None = None
        self.crypto_monitor: CryptoMonitorService | None = None

    # ── setup_hook ────────────────────────────────────────────────────────────
    async def setup_hook(self) -> None:
        # Database
        self.db = Database(Config.DATABASE_URL)
        await self.db.connect()
        await self.db.create_tables()
        logger.info("Database connected and schema applied.")

        # Services
        self.house_wallet = HouseWalletManager(self.db)
        self.wallet_service = WalletService(self.db, self.house_wallet)
        self.crypto_monitor = CryptoMonitorService(self.db, self.wallet_service)

        # Load cogs
        for cog_path in COGS:
            try:
                await self.load_extension(cog_path)
                logger.info("Loaded cog: %s", cog_path)
            except Exception as exc:
                logger.error("Failed to load cog %s: %s", cog_path, exc, exc_info=True)

        # Sync slash commands
        if Config.GUILD_ID:
            guild = discord.Object(id=Config.GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            logger.info("Synced %d commands to guild %d.", len(synced), Config.GUILD_ID)
        else:
            synced = await self.tree.sync()
            logger.info("Synced %d global commands.", len(synced))

        # Start background tasks
        asyncio.create_task(self.crypto_monitor.start_monitoring())

    # ── events ────────────────────────────────────────────────────────────────
    async def on_ready(self) -> None:
        logger.info("Bot ready as %s (ID: %d)", self.user, self.user.id)
        await self.change_presence(
            activity=discord.Activity(
                type=discord.ActivityType.playing, name="🎰 Crypto Casino"
            )
        )

    async def on_application_command_error(
        self, interaction: discord.Interaction, error: Exception
    ) -> None:
        if isinstance(error, discord.app_commands.CommandOnCooldown):
            await interaction.response.send_message(
                f"⏱️ Slow down! Retry in **{error.retry_after:.1f}s**.", ephemeral=True
            )
        elif isinstance(error, discord.app_commands.MissingPermissions):
            await interaction.response.send_message(
                "🚫 You don't have permission to use that command.", ephemeral=True
            )
        else:
            logger.error("App-command error: %s", error, exc_info=True)
            msg = "❌ An unexpected error occurred. Please try again later."
            try:
                await interaction.response.send_message(msg, ephemeral=True)
            except discord.InteractionResponded:
                await interaction.followup.send(msg, ephemeral=True)

    async def close(self) -> None:
        logger.info("Shutting down…")
        if self.crypto_monitor:
            await self.crypto_monitor.stop()
        if self.db:
            await self.db.close()
        await super().close()


# ── entry point ───────────────────────────────────────────────────────────────
async def main() -> None:
    bot = CasinoBot()
    async with bot:
        await bot.start(Config.DISCORD_TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
