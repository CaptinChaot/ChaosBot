import os
import discord
import aiohttp
from discord.ext import commands, tasks
from utils.logger import logger, guild_log
from utils.config import config
from utils.guild_config import get_guild_config


class TwitchLive(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.access_token = None
        # Live-Status je Twitch-Name. Fehlt ein Name, ist es sein erster Check:
        # dann nur Status merken, nicht ankündigen (z.B. nach einem Bot-Neustart).
        self.was_live: dict[str, bool] = {}

        # Secrets kommen jetzt aus der .env (nicht mehr aus config.yaml → die liegt auf GitHub!)
        self.client_id = os.getenv("TWITCH_CLIENT_ID")
        self.client_secret = os.getenv("TWITCH_CLIENT_SECRET")
        if not self.client_id or not self.client_secret:
            logger.error("Twitch: TWITCH_CLIENT_ID / TWITCH_CLIENT_SECRET fehlen in der .env – Live-Check AUS.")
            return

        self.check_stream.start()

    def cog_unload(self):
        if self.check_stream.is_running():
            self.check_stream.cancel()

    async def get_access_token(self):
        async with aiohttp.ClientSession() as session:
            async with session.post(
                "https://id.twitch.tv/oauth2/token",
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "grant_type": "client_credentials"
                }
            ) as resp:
                resp.raise_for_status()
                data = await resp.json()
                self.access_token = data.get("access_token")

    async def fetch_stream_data(self, username: str):
        if not self.access_token:
            await self.get_access_token()

        headers = {
            "Client-ID": self.client_id,
            "Authorization": f"Bearer {self.access_token}"
        }

        timeout = aiohttp.ClientTimeout(total=10)

        async with aiohttp.ClientSession(timeout=timeout) as session:

            async def _get_json(url: str):
                async with session.get(url, headers=headers) as resp:
                    if resp.status == 401:
                        self.access_token = None
                        await self.get_access_token()
                        headers["Authorization"] = f"Bearer {self.access_token}"

                        async with session.get(url, headers=headers) as retry_resp:
                            retry_resp.raise_for_status()
                            return await retry_resp.json()

                    resp.raise_for_status()
                    return await resp.json()

            stream_data = await _get_json(
                f"https://api.twitch.tv/helix/streams?user_login={username}"
            )
            user_data = await _get_json(
                f"https://api.twitch.tv/helix/users?login={username}"
            )

        return stream_data.get("data", []), user_data.get("data", [])

    def guilds_by_username(self) -> dict[str, list[discord.Guild]]:
        """Welcher Twitch-Kanal wird auf welchen Servern angekündigt?"""
        result: dict[str, list[discord.Guild]] = {}
        for guild in self.bot.guilds:
            guild_cfg = get_guild_config(guild.id)
            username = str(guild_cfg.twitch.get("username") or "").strip().lower()
            if username and guild_cfg.get_id("twitch", "announce_channel"):
                result.setdefault(username, []).append(guild)
        return result

    @tasks.loop(seconds=60)
    async def check_stream(self):
        # Jeden Twitch-Kanal nur einmal abfragen, auch wenn mehrere Server ihn nutzen
        for username, guilds in self.guilds_by_username().items():
            await self.check_username(username, guilds)

    async def check_username(self, username: str, guilds: list[discord.Guild]):
        try:
            streams, users = await self.fetch_stream_data(username)
            is_live = len(streams) > 0
            was_live = self.was_live.get(username)
            self.was_live[username] = is_live

            if was_live is None or was_live or not is_live:
                return

            user = users[0] if users else None
            for guild in guilds:
                try:
                    await self.announce(guild, username, streams[0], user)
                except discord.HTTPException as e:
                    guild_log(guild.id).warning(f"Twitch: Ankündigung auf {guild.name} fehlgeschlagen: {e}")

        except aiohttp.ClientConnectorDNSError as e:
            logger.warning(f"Twitch DNS/Netzproblem: {e}")
        except aiohttp.ClientError as e:
            logger.warning(f"Twitch ClientError: {e}")
        except Exception as e:
            logger.exception(f"Twitch Live Fehler: {e}")

    async def announce(self, guild: discord.Guild, username: str, stream: dict, user: dict | None):
        guild_cfg = get_guild_config(guild.id)
        channel = guild.get_channel(guild_cfg.get_id("twitch", "announce_channel"))
        role_id = guild_cfg.get_id("twitch", "announce_role")

        if not channel:
            guild_log(guild.id).warning(f"Twitch: Announcement Channel auf {guild.name} nicht gefunden")
            return

        title = stream["title"]
        game = stream["game_name"]
        viewers = stream["viewer_count"]
        started_at = stream["started_at"]

        thumbnail = stream["thumbnail_url"] \
            .replace("{width}", "1280") \
            .replace("{height}", "720")

        profile_image = user["profile_image_url"] if user else None

        embed = discord.Embed(
            title="🔴 Ich bin LIVE!" if guild.id == config.guild_id else f"🔴 {username} ist LIVE!",
            description=f"**{title}**",
            color=discord.Color.red(),
            url=f"https://twitch.tv/{username}"
        )

        embed.add_field(name="🎮 Spiel", value=game, inline=True)
        embed.add_field(name="👀 Zuschauer", value=str(viewers), inline=True)
        embed.add_field(
            name="⏱ Gestartet",
            value=f"<t:{int(discord.utils.parse_time(started_at).timestamp())}:R>",
            inline=True
        )

        embed.set_image(url=thumbnail)

        if profile_image:
            embed.set_thumbnail(url=profile_image)

        embed.set_footer(text="CaptinChaot Community" if guild.id == config.guild_id else guild.name)

        content = f"<@&{role_id}>" if role_id else ""
        await channel.send(content=content, embed=embed)

    @check_stream.before_loop
    async def before_check(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(TwitchLive(bot))