import asyncio

import discord
from discord import app_commands
from discord.ext import commands

from utils import faction_db as db
from utils.faction_db import Faction
from utils.guild_config import get_guild_config, update_setting
from utils.logger import guild_log
from utils.permissions import has_permission

MAX_FACTIONS = 25       # mehr passt nicht in die Vorschläge von Discord und nicht in eine Listen-Nachricht
MAX_NAME = 40
MAX_IMAGE_MB = 8

Name = app_commands.Range[str, 2, MAX_NAME]


def clean(text: str) -> str:
    return discord.utils.escape_markdown(text)


def build_list(guild: discord.Guild) -> list[discord.Embed]:
    """Alle Fraktionen als Embeds für EINE Nachricht (Discord erlaubt 4096 Zeichen pro Embed, 6000 pro Nachricht)."""
    pages = [""]
    for faction in db.get_factions(guild.id):
        role = guild.get_role(faction.role_id or 0)
        summary = " ".join(faction.description.split())
        summary = summary[:79] + "…" if len(summary) > 80 else summary
        entry = f"**{clean(faction.name)}**{f' · {role.mention}' if role else ''}\nLeitung: <@{faction.leader_id}>\n{summary}\n\n"
        if len(pages[-1]) + len(entry) > 4000:
            pages.append("")
        pages[-1] += entry
    embeds = [discord.Embed(description=page or "Noch keine Fraktionen.", color=discord.Color.blurple()) for page in pages]
    embeds[0].title = "🏴 Fraktionen"
    return embeds


class TextModal(discord.ui.Modal):
    """Formular für mehrzeiligen Text. Danach geht es in `done(interaction, *texte)` weiter."""
    def __init__(self, title: str, fields: list[discord.ui.Label], done):
        super().__init__(title=title)
        self.done = done
        self.inputs = [label.component for label in fields]
        for label in fields:
            self.add_item(label)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(await self.done(interaction, *(i.value.strip() for i in self.inputs)), ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        guild_log(interaction.guild_id).error(f"Fehler im Fraktions-Formular: {error}", exc_info=error)
        try:
            await interaction.followup.send("❌ Ein interner Fehler ist aufgetreten.", ephemeral=True)
        except discord.HTTPException:
            pass


def text_field(label: str, max_length: int, *, long: bool = True, default: str | None = None) -> discord.ui.Label:
    style = discord.TextStyle.paragraph if long else discord.TextStyle.short
    return discord.ui.Label(text=label, component=discord.ui.TextInput(style=style, max_length=max_length, default=default))


class Factions(commands.GroupCog, group_name="fraktion", group_description="Fraktionen verwalten und ankündigen"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.list_locks: dict[int, asyncio.Lock] = {}

    # ---------- Hilfen ----------

    @staticmethod
    def may_edit(member: discord.Member) -> bool:
        return has_permission(member, "fraktion")

    def may_post(self, member: discord.Member, faction: Faction) -> bool:
        return member.id == faction.leader_id or self.may_edit(member)

    @staticmethod
    def find(guild_id: int, value: str) -> Faction | None:
        """value ist die ID aus den Vorschlägen oder ein von Hand getippter Name."""
        factions = db.get_factions(guild_id)
        return (next((f for f in factions if str(f.id) == value), None)
                or next((f for f in factions if f.name.lower() == value.strip().lower()), None))

    async def suggest(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return [
            app_commands.Choice(name=f.name, value=str(f.id))
            for f in db.get_factions(interaction.guild_id)
            if current.lower() in f.name.lower() and self.may_post(interaction.user, f)
        ][:25]

    @staticmethod
    def check_image(image: discord.Attachment | None) -> str | None:
        if image is None:
            return None
        if (image.content_type or "").split("/")[0] != "image":
            return "❌ Das ist kein Bild."
        if image.size > MAX_IMAGE_MB * 1024 * 1024:
            return f"❌ Das Bild ist zu groß (höchstens {MAX_IMAGE_MB} MB)."
        return None

    async def announce(self, guild: discord.Guild, faction: Faction, author: discord.Member, title: str, text: str,
                       *, image: discord.Attachment | None = None, ping: bool = False) -> str:
        """Postet in den Ankündigungs-Channel. Rückgabe: Satz für die Antwort an den User."""
        cfg = get_guild_config(guild.id)
        channel = guild.get_channel(cfg.get_id("factions", "announce_channel"))
        if channel is None:
            return "⚠️ Es wurde nichts angekündigt, weil noch kein Channel festgelegt ist → `/setup fraktionen`"

        role = guild.get_role(faction.role_id or 0)
        embed = discord.Embed(
            title=title, description=text,
            color=role.color if role and role.color.value else discord.Color.blurple(),
            timestamp=discord.utils.utcnow())
        embed.add_field(name="Leitung", value=f"<@{faction.leader_id}>")
        if role:
            embed.add_field(name="Rolle", value=role.mention)
        embed.set_footer(text=f"{faction.name} · von {author.display_name}")

        note, files = "", []
        if image:
            try:
                # Neu hochladen: Links auf Anhänge von Slash-Commands laufen bei Discord ab
                file = await image.to_file(filename=f"bild.{(image.content_type or 'image/png').split('/')[1].split(';')[0].split('+')[0]}")
                files.append(file)
                embed.set_image(url=f"attachment://{file.filename}")
            except discord.HTTPException:
                note = "\n⚠️ Das Bild konnte nicht geladen werden."

        ping_role = guild.get_role(cfg.get_id("factions", "ping_role")) if ping else None
        try:
            message = await channel.send(
                ping_role.mention if ping_role else None, embed=embed, files=files,
                # Texte kommen von Spielern: nur die festgelegte Rolle darf gepingt werden, nie @everyone
                allowed_mentions=discord.AllowedMentions(everyone=False, users=False, roles=[ping_role] if ping_role else False))
        except discord.HTTPException as e:
            guild_log(guild.id).warning(f"FRAKTION | Ankündigung fehlgeschlagen: {e}")
            return f"⚠️ Die Ankündigung in {channel.mention} hat nicht geklappt: {e}"
        return f"📢 Angekündigt: {message.jump_url}{note}"

    async def refresh_list(self, guild: discord.Guild) -> str:
        """Bringt die Listen-Nachricht auf den neuesten Stand. Rückgabe: Warnung oder ""."""
        async with self.list_locks.setdefault(guild.id, asyncio.Lock()):
            cfg = get_guild_config(guild.id)
            channel = guild.get_channel(cfg.get_id("factions", "list_channel"))
            if channel is None:
                return "\nℹ️ Es gibt noch keine automatische Liste → `/setup fraktionen`"
            embeds = build_list(guild)
            message_id = cfg.get_id("factions", "list_message")
            try:
                if message_id:
                    try:
                        await channel.get_partial_message(message_id).edit(embeds=embeds)
                        return ""
                    except discord.NotFound:
                        pass  # von Hand gelöscht → neu schicken
                message = await channel.send(embeds=embeds, allowed_mentions=discord.AllowedMentions.none())
                update_setting(guild.id, "factions", "list_message", message.id)
                return ""
            except discord.HTTPException as e:
                guild_log(guild.id).warning(f"FRAKTION | Liste konnte nicht aktualisiert werden: {e}")
                return f"\n⚠️ Die Liste in {channel.mention} konnte ich nicht aktualisieren: {e}"

    async def deny(self, interaction: discord.Interaction, text: str):
        await interaction.response.send_message(text, ephemeral=True)

    # ---------- Befehle ----------

    @app_commands.command(name="erstellen", description="Neue Fraktion anlegen und ankündigen")
    @app_commands.describe(name="Name der Fraktion", leitung="Wer leitet die Fraktion?",
                           rolle="Discord-Rolle der Fraktion (optional)", bild="Logo oder Bild für die Ankündigung (optional)")
    async def erstellen(self, interaction: discord.Interaction, name: Name, leitung: discord.Member,
                        rolle: discord.Role | None = None, bild: discord.Attachment | None = None):
        name = " ".join(name.split())
        error = self.check_image(bild)
        if not self.may_edit(interaction.user):
            error = "❌ Fraktionen anlegen können nur Admins."
        elif len(name) < 2:
            error = "❌ Der Name ist zu kurz."
        elif leitung.bot:
            error = "❌ Ein Bot kann keine Fraktion leiten."
        elif rolle and rolle.is_default():
            error = "❌ @everyone geht hier nicht."
        elif self.find(interaction.guild_id, name):
            error = f"❌ **{clean(name)}** gibt es schon."
        elif len(db.get_factions(interaction.guild_id)) >= MAX_FACTIONS:
            error = f"❌ Mehr als {MAX_FACTIONS} Fraktionen gehen nicht."
        if error:
            return await self.deny(interaction, error)

        async def done(inter: discord.Interaction, description: str) -> str:
            faction = db.add_faction(inter.guild_id, name, description, leitung.id, rolle.id if rolle else None)
            if faction is None:
                return f"❌ **{clean(name)}** gibt es schon."
            guild_log(inter.guild_id).info(f"FRAKTION | {inter.user} hat {name} angelegt")
            result = await self.announce(inter.guild, faction, inter.user, f"🆕 Neue Fraktion: {clean(name)}", description, image=bild, ping=True)
            return f"✅ **{clean(name)}** ist angelegt.\n{result}{await self.refresh_list(inter.guild)}"

        await interaction.response.send_modal(TextModal("Neue Fraktion", [text_field("Beschreibung", 1000)], done))

    @app_commands.command(name="update", description="Neuigkeit einer Fraktion ankündigen (Leitung oder Admin)")
    @app_commands.describe(fraktion="Welche Fraktion?", bild="Bild für die Ankündigung (optional)")
    @app_commands.autocomplete(fraktion=suggest)
    async def update(self, interaction: discord.Interaction, fraktion: str, bild: discord.Attachment | None = None):
        faction = self.find(interaction.guild_id, fraktion)
        if faction is None:
            return await self.deny(interaction, "❌ Diese Fraktion gibt es nicht.")
        if not self.may_post(interaction.user, faction):
            return await self.deny(interaction, "❌ Das kann nur die Leitung dieser Fraktion oder ein Admin.")
        if error := self.check_image(bild):
            return await self.deny(interaction, error)

        async def done(inter: discord.Interaction, title: str, text: str) -> str:
            # Neu laden: Während das Formular offen war, kann sich etwas geändert haben
            current = self.find(inter.guild_id, str(faction.id))
            if current is None or not self.may_post(inter.user, current):
                return "❌ Die Fraktion wurde inzwischen geändert oder aufgelöst."
            guild_log(inter.guild_id).info(f"FRAKTION | {inter.user} hat ein Update für {current.name} geschrieben")
            return await self.announce(inter.guild, current, inter.user, f"📰 {clean(current.name)}: {clean(title)}", text, image=bild)

        await interaction.response.send_modal(TextModal(
            "Fraktions-Update", [text_field("Überschrift", 80, long=False), text_field("Text", 2000)], done))

    @app_commands.command(name="bearbeiten", description="Name, Leitung, Rolle oder Beschreibung ändern")
    @app_commands.describe(fraktion="Welche Fraktion?", name="Neuer Name", leitung="Neue Leitung", rolle="Neue Rolle",
                           beschreibung="Beschreibung ändern? Öffnet ein Formular", ankuendigen="Änderung ankündigen? (Standard: nein)")
    @app_commands.autocomplete(fraktion=suggest)
    async def bearbeiten(self, interaction: discord.Interaction, fraktion: str, name: Name | None = None,
                         leitung: discord.Member | None = None, rolle: discord.Role | None = None,
                         beschreibung: bool = False, ankuendigen: bool = False):
        faction = self.find(interaction.guild_id, fraktion)
        name = " ".join(name.split()) if name else None
        error = None
        if not self.may_edit(interaction.user):
            error = "❌ Fraktionen bearbeiten können nur Admins."
        elif faction is None:
            error = "❌ Diese Fraktion gibt es nicht."
        elif not (name or leitung or rolle or beschreibung):
            error = "❌ Gib an, was du ändern willst: Name, Leitung, Rolle oder Beschreibung."
        elif name and len(name) < 2:
            error = "❌ Der Name ist zu kurz."
        elif leitung and leitung.bot:
            error = "❌ Ein Bot kann keine Fraktion leiten."
        elif rolle and rolle.is_default():
            error = "❌ @everyone geht hier nicht."
        if error:
            return await self.deny(interaction, error)

        async def done(inter: discord.Interaction, description: str | None = None) -> str:
            current = self.find(inter.guild_id, str(faction.id))
            if current is None:
                return "❌ Die Fraktion wurde inzwischen aufgelöst."
            changes = []
            if name and name != current.name:
                changes.append(f"**Name:** {clean(current.name)} → {clean(name)}")
                current.name = name
            if leitung and leitung.id != current.leader_id:
                changes.append(f"**Leitung:** <@{current.leader_id}> → {leitung.mention}")
                current.leader_id = leitung.id
            if rolle and rolle.id != current.role_id:
                changes.append(f"**Rolle:** {rolle.mention}")
                current.role_id = rolle.id
            if description and description != current.description:
                changes.append(f"**Beschreibung:**\n{description}")
                current.description = description
            if not changes:
                return "ℹ️ Es hat sich nichts geändert."
            if not db.update_faction(current):
                return f"❌ **{clean(current.name)}** gibt es schon."
            guild_log(inter.guild_id).info(f"FRAKTION | {inter.user} hat {current.name} bearbeitet")
            result = ""
            if ankuendigen:
                result = "\n" + await self.announce(inter.guild, current, inter.user, f"🔄 Änderung bei {clean(current.name)}", "\n".join(changes))
            return f"✅ **{clean(current.name)}** ist geändert.{result}{await self.refresh_list(inter.guild)}"

        if beschreibung:
            await interaction.response.send_modal(TextModal(
                "Fraktion bearbeiten", [text_field("Beschreibung", 1000, default=faction.description)], done))
        else:
            await interaction.response.defer(ephemeral=True, thinking=True)
            await interaction.followup.send(await done(interaction), ephemeral=True)

    @app_commands.command(name="aufloesen", description="Fraktion auflösen und das ankündigen")
    @app_commands.describe(fraktion="Welche Fraktion?", grund="Steht in der Ankündigung (optional)")
    @app_commands.autocomplete(fraktion=suggest)
    async def aufloesen(self, interaction: discord.Interaction, fraktion: str, grund: app_commands.Range[str, 1, 500] | None = None):
        if not self.may_edit(interaction.user):
            return await self.deny(interaction, "❌ Fraktionen auflösen können nur Admins.")
        faction = self.find(interaction.guild_id, fraktion)
        if faction is None or not db.delete_faction(interaction.guild_id, faction.id):
            return await self.deny(interaction, "❌ Diese Fraktion gibt es nicht.")

        await interaction.response.defer(ephemeral=True, thinking=True)
        guild_log(interaction.guild_id).info(f"FRAKTION | {interaction.user} hat {faction.name} aufgelöst")
        result = await self.announce(interaction.guild, faction, interaction.user, f"⚫ Aufgelöst: {clean(faction.name)}",
                                     grund or "Die Fraktion wurde aufgelöst.")
        await interaction.followup.send(
            f"✅ **{clean(faction.name)}** ist aufgelöst. Die Discord-Rolle bleibt bestehen.\n{result}{await self.refresh_list(interaction.guild)}",
            ephemeral=True)

    @app_commands.command(name="liste", description="Zeigt dir den aktuellen Stand aller Fraktionen")
    async def liste(self, interaction: discord.Interaction):
        # Nur eine Momentaufnahme. Die Nachricht im Listen-Channel aktualisiert sich dagegen von selbst.
        channel_id = get_guild_config(interaction.guild_id).get_id("factions", "list_channel")
        await interaction.response.send_message(
            f"Immer aktuell in <#{channel_id}>" if channel_id else None, embeds=build_list(interaction.guild), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Factions(bot))
