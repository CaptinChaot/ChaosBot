import discord
from discord.ext import tasks, commands
from utils.guild_config import get_guild_config
from utils.logger import guild_log
import aiohttp
import asyncio

class StatusChannels(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

        self.update_status_channels.start()

    def cog_unload(self):
        if self.update_status_channels.is_running():
            self.update_status_channels.cancel()

    async def check_dashboard(self) -> bool:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    "https://chaosbot.de/health",
                    timeout=aiohttp.ClientTimeout(total=5),
                    allow_redirects=False
                ) as res:
                    return res.status == 200
        except Exception:
            return False

    @tasks.loop(minutes=5)
    async def update_status_channels(self):
        # Dashboard nur einmal prüfen, egal wie viele Server es anzeigen
        dash_online = await self.check_dashboard()
        bot_name = "🟢 Bot: Aktiv" if self.bot.is_ready() else "🔴 Bot: Inaktiv"
        dash_name = "🟢 Dashboard: Aktiv" if dash_online else "🔴 Dashboard: Inaktiv"

        for guild in self.bot.guilds:
            guild_cfg = get_guild_config(guild.id)
            await self.rename_channel(guild, guild_cfg.get_id("channels", "bot_status"), bot_name)
            await self.rename_channel(guild, guild_cfg.get_id("channels", "dashboard_status"), dash_name)

    async def rename_channel(self, guild: discord.Guild, channel_id: int, new_name: str):
        channel = guild.get_channel(channel_id) if channel_id else None
        if channel is None or channel.name == new_name:
            return
        try:
            await channel.edit(name=new_name)
            guild_log(guild.id).info(f"[StatusChannels] {guild.name}: {new_name}")
        except discord.Forbidden:
            guild_log(guild.id).error(f"[StatusChannels] Keine Berechtigung für Status-Channel auf {guild.name}.")
        except discord.HTTPException as e:
            guild_log(guild.id).error(f"[StatusChannels] HTTP Fehler auf {guild.name}: {e}")

    @update_status_channels.before_loop
    async def before_update(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(15)


async def setup(bot: commands.Bot):
    await bot.add_cog(StatusChannels(bot))
