import json
import re

import discord
from discord import app_commands
from discord.ext import commands

from utils import application_db as db
from utils import modules
from utils.guild_config import get_guild_config
from utils.logger import guild_log
from utils.modals import TextModal, text_field
from utils.permissions import has_permission
from utils.transcript_db import save_transcript_message

# Die ersten vier Fragen sind für alle gleich, die fünfte passt zur Stelle. Mehr als 5 erlaubt Discord nicht.
# (Frage, Hinweis darunter, maximale Länge, mehrzeilig)
QUESTIONS = [
    ("Wie heißt du im Spiel?", None, 100, False),
    ("Warum möchtest du ins Team?", None, 900, True),
    ("Welche Erfahrung hast du?", "Keine? Kein Problem, schreib das einfach hin.", 900, True),
    ("Wann hast du Zeit?", "Zum Beispiel: Mo-Fr ab 17 Uhr, am Wochenende ganztags", 200, False),
]
LAST_QUESTION = {
    "supporter": ("Jemand wird im Support laut. Was tust du?", None, 900, True),
    "moderator": ("Zwei Spieler beschuldigen sich. Was tust du?", "Keiner von beiden hat einen Beweis.", 900, True),
    "social media team": ("Was kannst du für Social Media machen?", "Plattformen, Videos, Bilder, gern mit Link zu Beispielen", 900, True),
}
DEFAULT_LAST_QUESTION = ("Was sollten wir noch über dich wissen?", None, 900, True)


def get_positions(guild_id: int) -> list[str]:
    try:
        return json.loads(get_guild_config(guild_id).applications.get("positions") or "[]")
    except ValueError:
        return []


class OpenButton(discord.ui.View):
    """Der Knopf im Bewerbungs-Panel. Die Stellen werden erst beim Klick geladen, sind also immer aktuell."""
    def __init__(self, cog: "Applications"):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Jetzt bewerben", emoji="📝", style=discord.ButtonStyle.primary, custom_id="application_open")
    async def open(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if error := await self.cog.why_not(interaction):
            await interaction.followup.send(error, ephemeral=True)
            return
        await interaction.followup.send("Wofür möchtest du dich bewerben?", view=PositionView(self.cog, get_positions(interaction.guild_id)), ephemeral=True)


class PositionView(discord.ui.View):
    def __init__(self, cog: "Applications", positions: list[str]):
        super().__init__(timeout=300)
        self.cog = cog
        self.select.options = [discord.SelectOption(label=p, value=p) for p in positions]

    @discord.ui.select(placeholder="Stelle auswählen")
    async def select(self, interaction: discord.Interaction, select: discord.ui.Select):
        position = select.values[0]
        questions = QUESTIONS + [LAST_QUESTION.get(position.lower(), DEFAULT_LAST_QUESTION)]

        async def done(inter: discord.Interaction, *answers: str) -> str:
            return await self.cog.submit(inter, position, list(zip([q[0] for q in questions], answers)))

        await interaction.response.send_modal(TextModal(
            f"Bewerbung: {position}", [text_field(q, length, long=long, hint=hint) for q, hint, length, long in questions], done))


class DecisionButton(discord.ui.DynamicItem[discord.ui.Button], template=r"application_(?P<decision>yes|no):(?P<user_id>\d+)"):
    """Bewerber-ID steckt in der custom_id, deshalb gehen die Knöpfe auch nach einem Neustart noch."""
    def __init__(self, decision: str, user_id: int):
        yes = decision == "yes"
        super().__init__(discord.ui.Button(
            label="Annehmen" if yes else "Ablehnen", emoji="✅" if yes else "❌",
            style=discord.ButtonStyle.success if yes else discord.ButtonStyle.danger, custom_id=f"application_{decision}:{user_id}"))
        self.accepted = yes
        self.user_id = user_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(match["decision"], int(match["user_id"]))

    async def callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog("Applications")
        if cog is None:
            await interaction.response.send_message("❌ Bewerbungen sind gerade nicht aktiv.", ephemeral=True)
            return
        if not has_permission(interaction.user, "bewerbung"):
            await interaction.response.send_message("❌ Über Bewerbungen entscheiden nur Admins.", ephemeral=True)
            return
        message = interaction.message

        async def done(inter: discord.Interaction, note: str) -> str:
            return await cog.decide(inter, message, self.user_id, self.accepted, note)

        await interaction.response.send_modal(TextModal(
            "Bewerbung annehmen" if self.accepted else "Bewerbung ablehnen",
            [text_field("Nachricht an den Bewerber", 1000, required=False, hint="Freiwillig. Wird per DM mitgeschickt.")], done))


class Applications(commands.GroupCog, group_name="bewerbung", group_description="Bewerbungen fürs Team"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.panel_view = OpenButton(self)
        self.bot.add_view(self.panel_view)
        self.bot.add_dynamic_items(DecisionButton)

    async def cog_unload(self):
        self.panel_view.stop()
        self.bot.remove_dynamic_items(DecisionButton)

    @staticmethod
    def target_channel(guild: discord.Guild) -> discord.TextChannel | None:
        return guild.get_channel(get_guild_config(guild.id).get_id("applications", "channel"))

    async def why_not(self, interaction: discord.Interaction) -> str | None:
        """Grund, warum die Person sich gerade nicht bewerben kann. None = alles gut."""
        guild = interaction.guild
        if not modules.is_enabled(guild.id, "bewerbungen") or self.target_channel(guild) is None or not get_positions(guild.id):
            return "❌ Bewerbungen sind hier gerade geschlossen."
        existing = db.get_application(guild.id, interaction.user.id)
        if existing is None:
            return None
        position, channel_id, message_id = existing
        channel = guild.get_channel(channel_id)
        try:
            if channel:
                await channel.fetch_message(message_id)
                return f"⏳ Deine Bewerbung als **{position}** ist noch offen. Bitte warte auf die Antwort."
        except discord.NotFound:
            pass  # Team hat die Bewerbung von Hand gelöscht → neue erlauben
        except discord.HTTPException:
            return f"⏳ Deine Bewerbung als **{position}** ist noch offen. Bitte warte auf die Antwort."
        db.close_application(guild.id, interaction.user.id, message_id)
        return None

    async def submit(self, interaction: discord.Interaction, position: str, answers: list[tuple[str, str]]) -> str:
        guild, member = interaction.guild, interaction.user
        # Nochmal prüfen: Das Formular kann lange offen gewesen sein
        if error := await self.why_not(interaction):
            return error
        if position not in get_positions(guild.id):
            return f"❌ **{position}** wird gerade nicht mehr gesucht."

        channel = self.target_channel(guild)
        embed = discord.Embed(title=f"📝 Bewerbung: {position}", color=discord.Color.blurple(), timestamp=discord.utils.utcnow())
        embed.description = f"{member.mention} ({member})\nDiscord-Account seit {discord.utils.format_dt(member.created_at, 'D')}"
        embed.set_thumbnail(url=member.display_avatar.url)
        for question, answer in answers:
            embed.add_field(name=question, value=answer or "—", inline=False)
        view = discord.ui.View(timeout=None)
        view.add_item(DecisionButton("yes", member.id))
        view.add_item(DecisionButton("no", member.id))

        ping = guild.get_role(get_guild_config(guild.id).get_id("applications", "ping_role"))
        try:
            message = await channel.send(
                ping.mention if ping else None, embed=embed, view=view,
                allowed_mentions=discord.AllowedMentions(everyone=False, users=False, roles=[ping] if ping else False))
        except discord.HTTPException as e:
            guild_log(guild.id).error(f"BEWERBUNG | konnte nicht gesendet werden: {e}")
            return "❌ Deine Bewerbung konnte nicht gesendet werden. Bitte sag dem Team Bescheid."

        if not db.save_application(guild.id, member.id, position, channel.id, message.id):
            await message.delete()  # zweimal gleichzeitig abgeschickt
            return "⏳ Du hast schon eine offene Bewerbung."
        # Wird wie ein Ticket-Verlauf nach Ablauf der Frist automatisch gelöscht (Datenschutz)
        save_transcript_message(guild.id, channel.id, message.id)
        guild_log(guild.id).info(f"BEWERBUNG | {member} als {position}")
        return f"✅ Deine Bewerbung als **{position}** ist beim Team. Die Antwort bekommst du per DM, lass deine DMs also bitte offen."

    async def decide(self, interaction: discord.Interaction, message: discord.Message, user_id: int, accepted: bool, note: str) -> str:
        guild = interaction.guild
        existing = db.get_application(guild.id, user_id)
        if existing is None or not db.close_application(guild.id, user_id, message.id):
            return "ℹ️ Über diese Bewerbung wurde schon entschieden."
        position = existing[0]
        verdict = "angenommen" if accepted else "abgelehnt"
        guild_log(guild.id).info(f"BEWERBUNG | {interaction.user} hat {user_id} als {position} {verdict}")

        text = (f"🎉 Deine Bewerbung als **{position}** auf **{guild.name}** wurde angenommen! Das Team meldet sich bei dir."
                if accepted else f"Deine Bewerbung als **{position}** auf **{guild.name}** wurde leider abgelehnt.")
        if note:
            text += f"\n\n**Nachricht vom Team:**\n{note}"
        try:
            user = guild.get_member(user_id) or await self.bot.fetch_user(user_id)
            await user.send(text)
            dm = "Die Person hat eine DM bekommen."
        except discord.HTTPException:
            dm = "⚠️ Die DM ging nicht raus (DMs zu oder nicht mehr auf dem Server). Sag bitte selbst Bescheid."

        embed = message.embeds[0] if message.embeds else discord.Embed(title=f"📝 Bewerbung: {position}")
        embed.color = discord.Color.green() if accepted else discord.Color.red()
        embed.add_field(name="Entscheidung", inline=False,
                        value=f"{'✅ Angenommen' if accepted else '❌ Abgelehnt'} von {interaction.user.mention}" + (f"\n{note[:900]}" if note else ""))
        try:
            await message.edit(embed=embed, view=None)
        except discord.HTTPException as e:
            guild_log(guild.id).warning(f"BEWERBUNG | Nachricht konnte nicht aktualisiert werden: {e}")
        hint = " Die Rolle vergibst du bitte selbst." if accepted else ""
        return f"✅ Bewerbung {verdict}. {dm}{hint}"

    @app_commands.command(name="panel", description="Schickt die Nachricht mit dem Bewerben-Knopf in diesen Channel")
    async def panel(self, interaction: discord.Interaction):
        if not has_permission(interaction.user, "bewerbung"):
            await interaction.response.send_message("❌ Das können nur Admins.", ephemeral=True)
            return
        if self.target_channel(interaction.guild) is None or not get_positions(interaction.guild_id):
            await interaction.response.send_message("❌ Bewerbungen sind noch nicht eingerichtet → `/setup bewerbungen`", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.send_panel(interaction.channel)
        await interaction.followup.send("✅ Panel ist da.", ephemeral=True)

    async def send_panel(self, channel: discord.abc.Messageable):
        embed = discord.Embed(
            title="📝 Werde Teil vom Team!", color=discord.Color.blurple(),
            description="Du hast Lust mitzuhelfen? Klick auf den Knopf, wähl deine Stelle und füll das Formular aus.\n\n"
                        "Die Antwort bekommst du per DM. Bitte bewirb dich nur einmal und hab etwas Geduld.")
        await channel.send(embed=embed, view=OpenButton(self))


async def setup(bot: commands.Bot):
    await bot.add_cog(Applications(bot))
