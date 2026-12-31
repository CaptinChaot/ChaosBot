import calendar
import discord
from datetime import datetime, time
from zoneinfo import ZoneInfo
from discord.ext import commands, tasks
from discord import app_commands
from utils.config import config
from utils.guild_config import get_guild_config
from utils import modules
from utils.logger import logger, guild_log
from utils.birthday_db import (save_birthday, get_birthday, get_todays_birthdays, delete_birthday)

# Der Container läuft auf UTC – Geburtstage sollen aber um Mitternacht DEUTSCHER Zeit kommen
BERLIN = ZoneInfo("Europe/Berlin")


def safe_birthday_date(year: int, month: int, day: int) -> datetime:
    """29.02. in Nicht-Schaltjahren → 01.03. (sonst crasht datetime)"""
    try:
        return datetime(year, month, day, tzinfo=BERLIN)
    except ValueError:
        return datetime(year, 3, 1, tzinfo=BERLIN)


class Birthday(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.check_birthdays.start()

    def cog_unload(self):
        self.check_birthdays.cancel()


    @app_commands.command(name="set_birthday", description="Trage deinen Geburtstag ein")
    @app_commands.describe(tag="Tag (1-31)", monat="Monat (1-12)", jahr="Jahr")
    async def set_birthday(self, interaction: discord.Interaction, tag: int, monat: int, jahr: int):
        await interaction.response.defer(ephemeral=True)

        # Ohne Geburtstags-Channel wird nie gratuliert → dann auch kein Geburtsdatum speichern (Datenschutz)
        if not get_guild_config(interaction.guild_id).get_id("birthday", "channel_id"):
            await interaction.followup.send("❌ Geburtstage sind auf diesem Server nicht aktiv.", ephemeral=True)
            return

        try:
            datetime(year=jahr, month=monat, day=tag)
        except ValueError:
            await interaction.followup.send("Ungültiges Datum. Bitte gib dein Geburtstag im Format TT.MM.JJJJ ein.")
            return
        
        if jahr < 1900 or datetime(jahr, monat, tag).date() > datetime.now(BERLIN).date():
            await interaction.followup.send("Ungültiges Jahr. Das Datum muss zwischen 1900 und heute liegen.")
            return
        save_birthday(interaction.guild_id, interaction.user.id, tag, monat, jahr)
        await interaction.followup.send(f"Dein Geburtstag wurde gespeichert: **{tag:02d}.{monat:02d}.{jahr}**",
                                        ephemeral=True)
        # Kein komplettes Geburtsdatum mehr ins Log – das landet sonst im Dashboard
        guild_log(interaction.guild_id).info(f"[Birthday] {interaction.user} hat seinen Geburtstag eingetragen")

    @app_commands.command(name="birthday", description="Zeigt deinen Geburtstag an")
    async def birthday(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        bd = get_birthday(interaction.guild_id, interaction.user.id)
        if not bd:
            await interaction.followup.send("Du hast deinen Geburtstag noch nicht eingetragen. Nutze /set_birthday, um deinen Geburtstag einzutragen.", ephemeral=True)
            return        
        
        today = datetime.now(BERLIN)
        age = today.year - bd['year'] - ((today.month, today.day) < (bd['month'], bd['day']))
        next_bd = safe_birthday_date(today.year, bd['month'], bd['day'])
        if next_bd.date() < today.date():
            next_bd = safe_birthday_date(today.year + 1, bd['month'], bd['day'])

        await interaction.followup.send(
            f"🎂 **{bd['day']:02d}.{bd['month']:02d}.{bd['year']}**\n"
            f"🎈 Du bist **{age} Jahre** alt\n"
            f"⏳ Nächster Geburtstag: <t:{int(next_bd.timestamp())}:R>",
            ephemeral=True
        )

    # Läuft jeden Tag GENAU um 00:00 deutscher Zeit
    # (vorher: alle 24h ab Bot-Start + "ist es 0 Uhr?"-Check → hat praktisch nie gepasst)
    @tasks.loop(time=time(hour=0, minute=0, tzinfo=BERLIN))
    async def check_birthdays(self):
        now = datetime.now(BERLIN)
        for guild in self.bot.guilds:
            try:
                await self.announce_for_guild(guild, now)
            except Exception as e:
                # Fehler auf einem Server darf die anderen nicht blockieren
                guild_log(guild.id).error(f"[Birthday] Fehler auf {guild.name}: {e}")

    async def announce_for_guild(self, guild: discord.Guild, now: datetime):
        channel_id = get_guild_config(guild.id).get_id("birthday", "channel_id")
        if not channel_id or not modules.is_enabled(guild.id, "geburtstage"):
            return

        channel = guild.get_channel(channel_id)
        if not channel:
            guild_log(guild.id).warning(f"[Birthday] Channel {channel_id} auf {guild.name} nicht gefunden.")
            return

        user_ids = get_todays_birthdays(guild.id, now.day, now.month)
        # Wer am 29.02. geboren ist, wird in Nicht-Schaltjahren am 01.03. gefeiert
        if (now.day, now.month) == (1, 3) and not calendar.isleap(now.year):
            user_ids += get_todays_birthdays(guild.id, 29, 2)

        for user_id in user_ids:
            member = guild.get_member(user_id)
            if not member:
                continue

            bd = get_birthday(guild.id, user_id)
            age = now.year - bd['year']

            embed = discord.Embed(
                title="🎉 Happy Birthday! 🎉",
                description=f"Alles Gute zum Geburtstag, {member.mention}! 🎂\nDu wirst heute **{age} Jahre** alt!",
                color=discord.Color.gold()
            )
            embed.set_thumbnail(url=member.display_avatar.url)
            await channel.send(embed=embed)
            guild_log(guild.id).info(f"Birthday announcement sent for {member}")

    @check_birthdays.before_loop
    async def before_check_birthdays(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        delete_birthday(member.guild.id, member.id)
        guild_log(member.guild.id).info(f"Deleted birthday for {member} (ID: {member.id}).")

async def setup(bot: commands.Bot):
    if config.features.get("birthday", False):
        await bot.add_cog(Birthday(bot))
        logger.info("Birthday Cog loaded")
    else:
        logger.info("Birthday Cog not loaded")

