import discord
from discord.ext import tasks, commands
from utils.guild_config import get_guild_config
from utils.logger import guild_log


class MemberCount(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.update_member_count.start()

    def cog_unload(self):
        if self.update_member_count.is_running():
            self.update_member_count.cancel()

    def get_real_member_count(self, guild: discord.Guild) -> int:
        return sum(1 for member in guild.members if not member.bot)

    @tasks.loop(minutes=5)
    async def update_member_count(self):
        for guild in self.bot.guilds:
            try:
                await self.update_guild(guild)
            except Exception as e:
                guild_log(guild.id).error(f"[MemberCount] Fehler auf {guild.name}: {e}")

    async def update_guild(self, guild: discord.Guild):
        channel_id = get_guild_config(guild.id).get_id("channels", "member_count_vc")
        if not channel_id:
            return  # auf diesem Server nicht eingerichtet

        channel = guild.get_channel(channel_id)
        if channel is None:
            guild_log(guild.id).warning(f"[MemberCount] Kanal {channel_id} auf {guild.name} nicht gefunden.")
            return

        # Sicherheitscheck: Falscher Channel?
        if not channel.name.startswith("👥"):
            guild_log(guild.id).error(
                f"[MemberCount] Kanal '{channel.name}' ({channel_id}) "
                f"sieht nicht wie ein Member-Count Channel aus – Update abgebrochen. "
                f"Bitte korrekte Channel-ID einrichten."
            )
            return

        count = self.get_real_member_count(guild)
        new_name = f"👥 Mitglieder: {count}"

        if channel.name == new_name:
            return  # Kein Update nötig → Rate Limit schonen

        try:
            await channel.edit(name=new_name)
            guild_log(guild.id).info(f"[MemberCount] Updated → {new_name}")
        except discord.Forbidden:
            guild_log(guild.id).error("[MemberCount] Keine Berechtigung – 'Kanäle verwalten' Permission für Bot prüfen.")
        except discord.HTTPException as e:
            guild_log(guild.id).error(f"[MemberCount] HTTP Fehler: {e}")

    @update_member_count.before_loop
    async def before_update_member_count(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if not member.bot:
            await self.update_guild(member.guild)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if not member.bot:
            await self.update_guild(member.guild)


async def setup(bot: commands.Bot):
    await bot.add_cog(MemberCount(bot))