import asyncio
import re
import time
from dataclasses import dataclass, field

import discord
from discord.ext import commands

from utils.guild_config import get_guild_config
from utils.logger import guild_log
from utils.permissions import get_user_perm_level, PermLevel

# So lange wird das Team für dieselbe Person nicht noch einmal gepingt (Schutz vor Rein-Raus-Spam)
PING_COOLDOWN = 120


@dataclass
class Case:
    """Eine wartende Person. Liegt nur im Arbeitsspeicher: Nach einem Neustart
    prüft der Knopf einfach selbst, ob die Person noch wartet."""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    message: discord.Message | None = None
    posted_at: float = float("-inf")  # wann zuletzt eine neue Meldung (mit Ping) rausging
    open: bool = False   # Meldung zeigt gerade "wartet"
    taken: bool = False


class TakeButton(discord.ui.DynamicItem[discord.ui.Button], template=r"support_take:(?P<user_id>\d+)"):
    """Die User-ID steckt in der custom_id, deshalb geht der Knopf auch nach einem Neustart noch."""
    def __init__(self, user_id: int):
        super().__init__(discord.ui.Button(
            label="Übernehmen", emoji="🙋", style=discord.ButtonStyle.success, custom_id=f"support_take:{user_id}"))
        self.user_id = user_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(int(match["user_id"]))

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        cog = interaction.client.get_cog("Support")
        text = await cog.take(interaction, self.user_id) if cog else "❌ Der Support-Warteraum ist gerade nicht aktiv."
        await interaction.followup.send(text, ephemeral=True)


def is_waiting(member: discord.Member | None) -> bool:
    if member is None or member.voice is None or member.voice.channel is None:
        return False
    return member.voice.channel.id == get_guild_config(member.guild.id).get_id("support", "waiting_room")


class Support(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.cases: dict[tuple[int, int], Case] = {}

    async def cog_load(self):
        self.bot.add_dynamic_items(TakeButton)

    async def cog_unload(self):
        self.bot.remove_dynamic_items(TakeButton)

    def get_case(self, guild_id: int, user_id: int) -> Case:
        # Alte, erledigte Fälle wegräumen, damit die Liste nicht endlos wächst
        now = time.monotonic()
        for key, case in list(self.cases.items()):
            if not case.open and not case.lock.locked() and now - case.posted_at > PING_COOLDOWN:
                del self.cases[key]
        return self.cases.setdefault((guild_id, user_id), Case())

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        if member.bot or before.channel == after.channel:
            return  # z.B. nur stummgeschaltet
        waiting_room = get_guild_config(member.guild.id).get_id("support", "waiting_room")
        if not waiting_room or waiting_room not in (getattr(before.channel, "id", 0), getattr(after.channel, "id", 0)):
            return

        case = self.get_case(member.guild.id, member.id)
        async with case.lock:
            # Nicht auf das Event verlassen, sondern nachsehen: Bis wir dran sind, kann die Person schon weg sein.
            if is_waiting(member):
                await self.announce(member, case)
            elif case.open:
                await self.close(case, f"⚪ **{discord.utils.escape_markdown(member.display_name)}** hat den Warteraum wieder verlassen.")

    async def announce(self, member: discord.Member, case: Case):
        if get_user_perm_level(member) >= PermLevel.SUPPORT:
            return  # Team wartet nicht auf Support
        cfg = get_guild_config(member.guild.id)
        channel = member.guild.get_channel(cfg.get_id("support", "ping_channel"))
        if channel is None:
            guild_log(member.guild.id).warning("SUPPORT | Ping-Channel nicht gefunden → /setup support")
            return

        role = member.guild.get_role(cfg.get_id("roles", "supporter"))
        fresh = time.monotonic() - case.posted_at > PING_COOLDOWN
        text = (f"🔔 {role.mention if role else 'Support:'} **{discord.utils.escape_markdown(member.display_name)}** "
                f"({member.mention}) wartet in {member.voice.channel.mention} · <t:{int(time.time())}:R>")
        view = discord.ui.View(timeout=None)
        view.add_item(TakeButton(member.id))
        case.taken = False
        try:
            if case.message and not fresh:
                # Kurz raus und wieder rein: alte Meldung wieder öffnen statt eine neue zu schicken
                try:
                    await case.message.edit(content=text, view=view, allowed_mentions=discord.AllowedMentions.none())
                    case.open = True
                    return
                except discord.NotFound:
                    pass
            case.message = await channel.send(
                text, view=view, allowed_mentions=discord.AllowedMentions(everyone=False, users=False, roles=[role] if role and fresh else False))
            case.open = True
            if fresh:
                case.posted_at = time.monotonic()
        except discord.HTTPException as e:
            guild_log(member.guild.id).warning(f"SUPPORT | Meldung konnte nicht gesendet werden: {e}")

    async def close(self, case: Case, text: str):
        """Meldung als erledigt markieren (ohne Knopf)."""
        case.open = False
        try:
            await case.message.edit(content=text, view=None, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass  # Meldung wurde gelöscht

    async def take(self, interaction: discord.Interaction, user_id: int) -> str:
        staff, guild = interaction.user, interaction.guild
        if get_user_perm_level(staff) < PermLevel.SUPPORT:
            return "❌ Das kann nur das Support-Team."

        case = self.get_case(guild.id, user_id)
        async with case.lock:
            case.message = interaction.message
            if case.taken:
                return "ℹ️ Da war schon jemand schneller."
            member = guild.get_member(user_id)
            if not is_waiting(member):
                await self.close(case, f"⚪ <@{user_id}> wartet nicht mehr.")
                return "ℹ️ Die Person ist nicht mehr im Warteraum."

            target = staff.voice.channel if staff.voice else None
            if target is None or target == member.voice.channel:
                return "❌ Geh zuerst selbst in einen Support-Call und drück dann nochmal. Ich ziehe die Person dann zu dir."
            try:
                await member.move_to(target, reason=f"Support übernommen von {staff}")
            except discord.Forbidden:
                return f"❌ Ich darf niemanden nach {target.mention} ziehen. Mir fehlt dort „Mitglieder verschieben“ oder „Verbinden“."
            except discord.HTTPException as e:
                return f"❌ Verschieben hat nicht geklappt: {e}"

            case.taken = True
            await self.close(case, f"✅ **{discord.utils.escape_markdown(member.display_name)}** wurde von {staff.mention} übernommen.")
            guild_log(guild.id).info(f"SUPPORT | {staff} hat {member} übernommen")
            return f"✅ {member.mention} ist jetzt bei dir in {target.mention}."


async def setup(bot: commands.Bot):
    await bot.add_cog(Support(bot))
