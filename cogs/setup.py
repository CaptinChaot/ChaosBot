import json
import re
import discord
from discord import app_commands
from discord.ext import commands

from utils.config import config
from utils.guild_config import get_guild_config, update_setting
from utils.logger import guild_log
from utils import channel_access, modules, server_layout, welcome_texts
from utils.modals import TextModal, text_field
from utils.settings_schema import ROLES, TEXT_CHANNELS, can_ping, log_value, may_configure, parse_positions, ping_hint

# /setup ausschalten: alle Werte, die dafür geleert werden
TURN_OFF = {name: [target] for name, target in TEXT_CHANNELS.items()} | {
    "Regeln": [("channels", "rules_channel"), ("rules", "message_id")],
    "Mitgliederzahl": [("channels", "member_count_vc")],
    "Tickets": [("tickets", "category_open"), ("tickets", "category_closed")],
    "Support-Warteraum": [("support", "waiting_room"), ("support", "ping_channel")],
    "Bewerbungen": [("applications", "channel"), ("applications", "ping_role"), ("applications", "positions")],
    "Fraktionen": [("factions", "announce_channel"), ("factions", "ping_role"), ("factions", "list_channel"), ("factions", "list_message")],
    "Twitch": [("twitch", "username"), ("twitch", "announce_channel"), ("twitch", "announce_role")],
}


def choices(names) -> list[app_commands.Choice[str]]:
    return [app_commands.Choice(name=name, value=name) for name in names]


class BuildConfirm(discord.ui.View):
    def __init__(self, start):
        super().__init__(timeout=600)
        self.start = start

    @discord.ui.button(label="Ja, aufbauen", emoji="🏗️", style=discord.ButtonStyle.success)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="🏗️ Ich baue, das dauert ungefähr eine Minute …", embed=None, view=None)
        await self.start(interaction)

    @discord.ui.button(label="Abbrechen", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="Abgebrochen, es wurde nichts angelegt.", embed=None, view=None)


class AccessConfirm(discord.ui.View):
    """Vorschau von /setup rechte. Nach dem Ändern gibt es einen Rückgängig-Knopf."""
    def __init__(self, plan: channel_access.Plan):
        super().__init__(timeout=600)
        self.plan = plan
        if not plan.own:
            self.remove_item(self.everything)
        if not plan.change:
            self.remove_item(self.normal)

    async def run(self, interaction: discord.Interaction, include_own: bool):
        self.stop()
        await interaction.response.edit_message(content="🔐 Ich stelle die Rechte um …", embed=None, view=None)
        old, failed = await channel_access.apply(self.plan, include_own=include_own, reason=f"/setup rechte von {interaction.user}")
        guild_log(interaction.guild_id).info(
            f"SETUP | {interaction.user} | Rechte „{channel_access.LEVELS[self.plan.level]}“ für {', '.join(c.name for c in old) or 'nichts'}")
        text = f"✅ Fertig, {len(old)} geändert."
        if failed:
            text += f"\n⚠️ Nicht geklappt: {', '.join(c.mention for c in failed)[:1500]}"
        text += "\nPrüfen: Servereinstellungen → Rollen → bei der Rolle auf die drei Punkte → „Server als Rolle ansehen“."
        await interaction.edit_original_response(content=text, view=AccessUndo(old) if old else None)

    @discord.ui.button(label="Übernehmen", emoji="✅", style=discord.ButtonStyle.success)
    async def normal(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.run(interaction, False)

    @discord.ui.button(label="Auch Channels mit eigenen Rechten", style=discord.ButtonStyle.danger)
    async def everything(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.run(interaction, True)

    @discord.ui.button(label="Abbrechen", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="Abgebrochen, es wurde nichts geändert.", embed=None, view=None)


class AccessUndo(discord.ui.View):
    def __init__(self, old: dict):
        super().__init__(timeout=840)  # länger als 15 Minuten kann der Bot die Nachricht nicht mehr ändern
        self.old = old

    @discord.ui.button(label="Rückgängig", emoji="↩️", style=discord.ButtonStyle.secondary)
    async def undo(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="↩️ Ich stelle die alten Rechte wieder her …", view=None)
        failed = await channel_access.restore(self.old, f"Rückgängig von {interaction.user}")
        guild_log(interaction.guild_id).info(f"SETUP | {interaction.user} | Rechte rückgängig gemacht")
        text = "↩️ Die alten Rechte sind wieder da."
        if failed:
            text += f"\n⚠️ Nicht geklappt: {', '.join(c.mention for c in failed)[:1500]}"
        await interaction.edit_original_response(content=text)


@app_commands.default_permissions(administrator=True)
class Setup(commands.GroupCog, group_name="setup", group_description="Richtet den Bot auf diesem Server ein"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.building: set[int] = set()  # Server, auf denen gerade gebaut wird

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Gilt für alle /setup-Befehle. default_permissions allein reicht nicht,
        weil man das in den Servereinstellungen ändern kann."""
        allowed = may_configure(interaction.user)
        if not allowed:
            await interaction.response.send_message("❌ Du darfst den Bot hier nicht einrichten.", ephemeral=True)
        return allowed

    def save(self, interaction: discord.Interaction, section: str, key: str, value):
        update_setting(interaction.guild_id, section, key, value)
        guild_log(interaction.guild_id).info(f"SETUP | {interaction.guild.name} | {interaction.user} | {section}.{key} = {log_value(value)}")

    async def switch_on(self, interaction: discord.Interaction, key: str):
        """Wer eine Funktion einrichtet, will sie auch benutzen."""
        if get_guild_config(interaction.guild_id).modules.get(key) != "1":
            await modules.set_enabled(self.bot, interaction.guild_id, key, True)

    @app_commands.command(name="modul", description="Schaltet eine Funktion samt ihren Befehlen auf diesem Server an oder aus")
    @app_commands.describe(modul="Welche Funktion?", an="An oder aus?")
    @app_commands.choices(modul=[app_commands.Choice(name=m.label, value=key) for key, m in modules.MODULES.items()])
    async def modul(self, interaction: discord.Interaction, modul: str, an: bool):
        await interaction.response.defer(ephemeral=True)
        ok = await modules.set_enabled(self.bot, interaction.guild_id, modul, an)
        guild_log(interaction.guild_id).info(f"SETUP | {interaction.guild.name} | {interaction.user} | Modul {modul} = {an}")
        module = modules.MODULES[modul]
        text = f"✅ **{module.label}** ist {'an' if an else 'aus'}. Befehle: {', '.join(f'`/{name}`' for name in module.commands)}"
        text += "\nLade Discord einmal neu (am PC Strg + R), damit sich die Befehlsliste ändert."
        if not an:
            text += "\nEingestellte Channels und gespeicherte Daten bleiben erhalten."
        if not ok:
            text += "\n⚠️ Discord hat die Befehlsliste nicht angenommen. Lade den Bot mit dem Recht „Befehle erstellen“ neu ein."
        await interaction.followup.send(text, ephemeral=True)

    @app_commands.command(name="channel", description="Legt einen Text-Channel fest (abschalten: /setup ausschalten)")
    @app_commands.choices(wofuer=choices(TEXT_CHANNELS))
    async def channel(self, interaction: discord.Interaction, wofuer: str, channel: discord.TextChannel):
        perms = channel.permissions_for(interaction.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links and perms.attach_files):
            await interaction.response.send_message(
                f"❌ In {channel.mention} fehlen mir Rechte: Kanal ansehen, Nachrichten senden, Links einbetten, Dateien anhängen.",
                ephemeral=True)
            return
        section, key = TEXT_CHANNELS[wofuer]
        self.save(interaction, section, key, channel.id)
        await interaction.response.send_message(f"✅ {wofuer}: {channel.mention}", ephemeral=True)

    @app_commands.command(name="willkommen", description="Ändert die Texte, mit denen der Bot neue Mitglieder begrüßt")
    async def willkommen(self, interaction: discord.Interaction):
        saved = get_guild_config(interaction.guild_id).get_text("welcome", "texts")
        current = "\n".join(welcome_texts.get_texts(interaction.guild_id, saved))
        await interaction.response.send_modal(TextModal("Willkommenstexte", [
            text_field("Ein Text pro Zeile, einer wird ausgelost", welcome_texts.MAX_TOTAL, default=current, required=False,
                       hint="{mention} {name} {server} {anzahl} {zeile} · #channelname wird anklickbar · leer = Standard"),
        ], self.save_welcome))

    async def save_welcome(self, interaction: discord.Interaction, text: str) -> str:
        value, error = welcome_texts.parse_texts(text)
        if error:
            return f"❌ {error}\nEs wurde nichts geändert. Dein Text zum Kopieren:\n```\n{text.replace('`', "'")[:1700]}\n```"
        guild = interaction.guild
        if value == "\n".join(welcome_texts.default_texts(guild.id)):
            value = None  # unverändert abgeschickt → weiter die Standardtexte benutzen
        self.save(interaction, "welcome", "texts", value)
        texts = welcome_texts.get_texts(guild.id, value)
        lines = [f"✅ Gespeichert. So sieht es bei dir aus ({len(texts)} {'Text' if len(texts) == 1 else 'Texte'}, einer wird ausgelost):"]
        if not get_guild_config(guild.id).get_id("channels", "welcome_channel"):
            lines.append("⚠️ Es gibt noch keinen Willkommens-Channel → `/setup channel`")
        for index, line in enumerate(texts):
            preview = "> " + welcome_texts.render(line, interaction.user).replace("\n", "\n> ")
            if sum(len(x) + 1 for x in lines) + len(preview) > 1900:
                lines.append(f"… und {len(texts) - index} weitere")
                break
            lines.append(preview)
        return "\n".join(lines)

    @app_commands.command(name="ausschalten", description="Schaltet eine Funktion auf diesem Server aus")
    @app_commands.choices(wofuer=choices(TURN_OFF))
    async def ausschalten(self, interaction: discord.Interaction, wofuer: str):
        for section, key in TURN_OFF[wofuer]:
            self.save(interaction, section, key, None)
        await interaction.response.send_message(f"✅ {wofuer}: ausgeschaltet", ephemeral=True)

    @app_commands.command(name="rolle", description="Legt fest, welche Rolle welches Bot-Level hat")
    @app_commands.choices(level=choices(ROLES))
    async def rolle(self, interaction: discord.Interaction, level: str, rolle: discord.Role):
        if rolle.is_default():
            await interaction.response.send_message("❌ @everyone geht hier nicht.", ephemeral=True)
            return
        self.save(interaction, "roles", ROLES[level], rolle.id)
        await interaction.response.send_message(f"✅ {level}: {rolle.mention}", ephemeral=True)

    @app_commands.command(name="rolle_entfernen", description="Nimmt einem Bot-Level die Rolle wieder weg")
    @app_commands.choices(level=choices(ROLES))
    async def rolle_entfernen(self, interaction: discord.Interaction, level: str):
        self.save(interaction, "roles", ROLES[level], None)
        await interaction.response.send_message(f"✅ {level}: entfernt", ephemeral=True)

    @app_commands.command(name="tickets", description="Legt die Kategorien für offene und archivierte Tickets fest")
    async def tickets(self, interaction: discord.Interaction, offen: discord.CategoryChannel, archiv: discord.CategoryChannel):
        if offen == archiv:
            await interaction.response.send_message("❌ Bitte zwei verschiedene Kategorien nehmen.", ephemeral=True)
            return
        self.save(interaction, "tickets", "category_open", offen.id)
        self.save(interaction, "tickets", "category_closed", archiv.id)
        await interaction.response.send_message(
            f"✅ Tickets: offen in **{offen.name}**, Archiv in **{archiv.name}**.\n"
            "Jetzt im gewünschten Channel `/send_ticket_panel` ausführen.", ephemeral=True)

    @app_commands.command(name="support", description="Meldet dem Team, wenn jemand im Support-Warteraum ist")
    @app_commands.describe(warteraum="Sprachchannel, in dem die Leute warten", ping_channel="Textchannel, in dem das Team gepingt wird")
    async def support(self, interaction: discord.Interaction, warteraum: discord.VoiceChannel, ping_channel: discord.TextChannel):
        guild = interaction.guild
        perms = ping_channel.permissions_for(guild.me)
        if not (perms.view_channel and perms.send_messages):
            await interaction.response.send_message(
                f"❌ In {ping_channel.mention} fehlen mir Rechte: Kanal ansehen, Nachrichten senden.", ephemeral=True)
            return
        if not warteraum.permissions_for(guild.me).view_channel:
            await interaction.response.send_message(
                f"❌ Ich kann {warteraum.mention} nicht sehen. Gib mir dort „Kanal ansehen“.", ephemeral=True)
            return
        self.save(interaction, "support", "waiting_room", warteraum.id)
        self.save(interaction, "support", "ping_channel", ping_channel.id)

        # Alles, was den Ping oder das Rüberziehen später still scheitern lassen würde, gleich hier sagen
        lines = [f"✅ Wer in {warteraum.mention} wartet, wird in {ping_channel.mention} gemeldet."]
        role = guild.get_role(get_guild_config(guild.id).get_id("roles", "supporter"))
        if role is None:
            lines.append("⚠️ Es gibt noch keine Supporter-Rolle, also wird niemand gepingt → `/setup rolle`")
        elif not can_ping(role, ping_channel):
            lines.append(ping_hint(role.mention))
        if not warteraum.permissions_for(guild.me).move_members:
            lines.append("⚠️ Mir fehlt „Mitglieder verschieben“. Ohne das Recht kann ich niemanden rüberziehen.")
        if ping_channel.permissions_for(guild.default_role).view_channel:
            lines.append(f"⚠️ {ping_channel.mention} ist für alle sichtbar. Besser nur fürs Team freigeben.")
        await interaction.response.send_message("\n".join(lines), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="bewerbungen", description="Channel und Stellen für Team-Bewerbungen")
    @app_commands.describe(channel="Hier landen die Bewerbungen, nur fürs Team sichtbar",
                           stellen="Mit Komma getrennt. Leer = Supporter, Moderator, Social Media Team",
                           ping="Wird bei neuen Bewerbungen gepingt (optional)")
    async def bewerbungen(self, interaction: discord.Interaction, channel: discord.TextChannel,
                          stellen: str = "Supporter, Moderator, Social Media Team", ping: discord.Role | None = None):
        guild = interaction.guild
        positions, position_error = parse_positions(stellen)
        perms = channel.permissions_for(guild.me)
        error = None
        if not (perms.view_channel and perms.send_messages and perms.embed_links and perms.read_message_history):
            error = f"❌ In {channel.mention} fehlen mir Rechte: Kanal ansehen, Nachrichten senden, Links einbetten, Nachrichtenverlauf anzeigen."
        elif channel.permissions_for(guild.default_role).view_channel:
            error = f"❌ {channel.mention} kann jeder sehen. Bewerbungen sind privat, bitte nimm einen Channel nur fürs Team."
        elif position_error:
            error = f"❌ {position_error}"
        elif ping and ping.is_default():
            error = "❌ @everyone geht hier nicht."
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        self.save(interaction, "applications", "channel", channel.id)
        self.save(interaction, "applications", "positions", json.dumps(positions, ensure_ascii=False))
        self.save(interaction, "applications", "ping_role", ping.id if ping else None)
        lines = [f"✅ Bewerbungen landen in {channel.mention}.", f"Stellen: {', '.join(positions)}",
                 f"Ping: {ping.mention if ping else '—'}", "Jetzt im gewünschten Channel `/bewerbung panel` ausführen."]
        if ping and not can_ping(ping, channel):
            lines.append(ping_hint(ping.mention))
        await interaction.response.send_message("\n".join(lines), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        await self.switch_on(interaction, "bewerbungen")

    @app_commands.command(name="fraktionen", description="Channels für Fraktions-Ankündigungen und die Fraktionsliste")
    @app_commands.describe(ankuendigungen="Hier landen neue Fraktionen und Updates",
                           liste="Hier hält der Bot eine Liste aller Fraktionen automatisch aktuell",
                           ping="Wird bei NEUEN Fraktionen gepingt (optional)")
    async def fraktionen(self, interaction: discord.Interaction, ankuendigungen: discord.TextChannel,
                         liste: discord.TextChannel, ping: discord.Role | None = None):
        guild = interaction.guild
        for channel in (ankuendigungen, liste):
            perms = channel.permissions_for(guild.me)
            if not (perms.view_channel and perms.send_messages and perms.embed_links and perms.attach_files):
                await interaction.response.send_message(
                    f"❌ In {channel.mention} fehlen mir Rechte: Kanal ansehen, Nachrichten senden, Links einbetten, Dateien anhängen.",
                    ephemeral=True)
                return
        if liste == ankuendigungen:
            await interaction.response.send_message(
                "❌ Bitte zwei verschiedene Channels nehmen, sonst rutscht die Liste zwischen den Ankündigungen weg.", ephemeral=True)
            return
        if ping and ping.is_default():
            await interaction.response.send_message("❌ @everyone geht hier nicht.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        if get_guild_config(guild.id).get_id("factions", "list_channel") != liste.id:
            self.save(interaction, "factions", "list_message", None)  # anderer Channel → dort neue Nachricht
        self.save(interaction, "factions", "announce_channel", ankuendigungen.id)
        self.save(interaction, "factions", "list_channel", liste.id)
        self.save(interaction, "factions", "ping_role", ping.id if ping else None)

        lines = [f"✅ Ankündigungen: {ankuendigungen.mention}", f"Liste: {liste.mention} (aktualisiert sich von selbst)",
                 f"Ping bei neuen Fraktionen: {ping.mention if ping else '—'}"]
        if ping and not can_ping(ping, ankuendigungen):
            lines.append(ping_hint(ping.mention))
        await self.switch_on(interaction, "fraktionen")
        cog = self.bot.get_cog("Factions")
        warning = await cog.refresh_list(guild) if cog else ""
        await interaction.followup.send("\n".join(lines) + warning, ephemeral=True)

    @app_commands.command(name="regeln", description="Rolle vergeben, wenn jemand mit ✅ auf die Regeln reagiert")
    @app_commands.describe(nachricht_id="ID der Regel-Nachricht", rolle="Rolle, die man dafür bekommt")
    async def regeln(self, interaction: discord.Interaction, channel: discord.TextChannel, nachricht_id: str, rolle: discord.Role):
        await interaction.response.defer(ephemeral=True)
        if rolle.is_default() or rolle.managed or rolle >= interaction.guild.me.top_role:
            await interaction.followup.send(
                "❌ Diese Rolle kann ich nicht vergeben. Zieh meine Bot-Rolle darüber.", ephemeral=True)
            return
        try:
            message = await channel.fetch_message(int(nachricht_id))
            await message.add_reaction("✅")
        except (ValueError, discord.NotFound):
            await interaction.followup.send("❌ Nachricht in diesem Channel nicht gefunden.", ephemeral=True)
            return
        except discord.HTTPException as e:
            await interaction.followup.send(f"❌ Ich kann dort nicht reagieren: {e}", ephemeral=True)
            return
        self.save(interaction, "channels", "rules_channel", channel.id)
        self.save(interaction, "rules", "message_id", message.id)
        self.save(interaction, "rules", "reaction_role", "rules_role")
        self.save(interaction, "roles", "rules_role", rolle.id)
        await interaction.followup.send(f"✅ Wer dort mit ✅ reagiert, bekommt {rolle.mention}.", ephemeral=True)

    @app_commands.command(name="mitgliederzahl", description="Voice-Channel, der die Mitgliederzahl anzeigt")
    async def mitgliederzahl(self, interaction: discord.Interaction, channel: discord.VoiceChannel):
        if not channel.name.startswith("👥"):
            await interaction.response.send_message(
                "❌ Der Channel wird umbenannt. Damit es nicht den falschen trifft, muss sein Name mit 👥 anfangen.",
                ephemeral=True)
            return
        self.save(interaction, "channels", "member_count_vc", channel.id)
        await interaction.response.send_message(f"✅ Mitgliederzahl: {channel.mention}", ephemeral=True)

    @app_commands.command(name="twitch", description="Kündigt an, wenn ein Twitch-Kanal live geht")
    @app_commands.describe(rolle="Wird bei jeder Ankündigung gepingt (optional)")
    async def twitch(self, interaction: discord.Interaction, kanalname: str, channel: discord.TextChannel, rolle: discord.Role | None = None):
        if not re.fullmatch(r"[A-Za-z0-9_]{3,25}", kanalname):
            await interaction.response.send_message("❌ Nur den Twitch-Namen angeben, keinen Link.", ephemeral=True)
            return
        self.save(interaction, "twitch", "username", kanalname.lower())
        self.save(interaction, "twitch", "announce_channel", channel.id)
        self.save(interaction, "twitch", "announce_role", rolle.id if rolle else None)
        text = f"✅ **{kanalname}** wird in {channel.mention} angekündigt."
        if rolle and not can_ping(rolle, channel):
            text += "\n" + ping_hint(rolle.mention)
        await interaction.response.send_message(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="automod", description="Schaltet AutoMod (Spam, Caps, Blacklist) an oder aus")
    @app_commands.describe(an="AutoMod an oder aus", einladungen="Auch Einladungen zu anderen Servern löschen?")
    async def automod(self, interaction: discord.Interaction, an: bool, einladungen: bool | None = None):
        main_guild = interaction.guild_id == config.guild_id
        if einladungen is not None:
            self.save(interaction, "automod", "invites", "1" if einladungen else "0")
        if not main_guild:
            self.save(interaction, "automod", "enabled", "1" if an else "0")
        cfg = get_guild_config(interaction.guild_id)
        text = "✅ AutoMod ist " + ("an. Verwarnungen führen automatisch zu Timeout, Kick und Bann." if cfg.automod_enabled else "aus.")
        if cfg.automod_enabled:
            text += f"\nEinladungen zu anderen Servern: {'werden gelöscht' if cfg.automod_invites else 'erlaubt'}"
        if main_guild:
            text += "\nℹ️ An und aus steht auf dem Hauptserver in der config.yaml, hier änderst du nur die Einladungen."
        await interaction.response.send_message(text, ephemeral=True)

    @app_commands.command(name="serveraufbau", description="Legt Rollen und Channels an und richtet den Bot ein (RP, Gaming oder Community)")
    @app_commands.describe(art="Was für ein Server soll es werden?")
    @app_commands.choices(art=[app_commands.Choice(name=t.label, value=key) for key, t in server_layout.TEMPLATES.items()])
    async def serveraufbau(self, interaction: discord.Interaction, art: str):
        template = server_layout.TEMPLATES[art]
        guild = interaction.guild
        if missing := server_layout.missing_permissions(guild):
            await interaction.response.send_message(f"❌ Dafür fehlen mir auf dem Server diese Rechte: `{', '.join(missing)}`", ephemeral=True)
            return
        embed = server_layout.preview(guild, template)
        if embed is None:
            await interaction.response.send_message("✅ Es ist schon alles da, ich muss nichts anlegen.", ephemeral=True)
            return

        async def start(inter: discord.Interaction):
            if guild.id in self.building:
                await inter.edit_original_response(content="⏳ Hier wird gerade schon gebaut.")
                return
            self.building.add(guild.id)
            try:
                lines = await server_layout.build(
                    self.bot, guild, template, lambda section, key, value: self.save(inter, section, key, value), inter.user)
            except discord.HTTPException as e:
                guild_log(guild.id).error(f"SETUP | Serveraufbau abgebrochen: {e}")
                lines = [f"❌ Discord hat abgebrochen: {e}", "Führ den Befehl einfach nochmal aus, ich mache dann da weiter, wo etwas fehlt."]
            finally:
                self.building.discard(guild.id)
            if get_guild_config(guild.id).get_id("factions", "announce_channel"):
                await self.switch_on(inter, "fraktionen")
            lines.append("Kontrolle: `/setup anzeigen`")
            await inter.edit_original_response(content="\n".join(lines))

        await interaction.response.send_message(embed=embed, view=BuildConfirm(start), ephemeral=True)

    @app_commands.command(name="rechte", description="Stellt ein, wer eine Kategorie oder einen Channel sehen und benutzen darf")
    @app_commands.describe(wo="Kategorie (mit allen Channels darin) oder ein einzelner Channel", wer="Wer soll reindürfen?",
                           zusatzrolle="Diese Rolle darf zusätzlich rein (optional)",
                           mitglieder="Rolle normaler Mitglieder, falls ich sie nicht selbst finde")
    @app_commands.choices(wer=[app_commands.Choice(name=name, value=key) for key, name in channel_access.LEVELS.items()])
    async def rechte(self, interaction: discord.Interaction, wo: str, wer: str,
                     zusatzrolle: discord.Role | None = None, mitglieder: discord.Role | None = None):
        where = channel_access.find_channel(interaction.guild, wo)
        if where is None:
            await interaction.response.send_message("❌ Das finde ich nicht. Bitte aus den Vorschlägen auswählen.", ephemeral=True)
            return
        roles = channel_access.known_roles(interaction.guild)
        if mitglieder:
            roles["rules_role"] = mitglieder
        error = channel_access.blocked_reason(where)
        if error:
            error = f"❌ {error}"
        elif not any(key in roles for key in channel_access.TEAM_KEYS):
            error = "❌ Ich kenne eure Teamrollen noch nicht. Leg sie erst mit `/setup rolle` fest."
        elif wer in ("member", "news") and "rules_role" not in roles:
            error = "❌ Ich weiß nicht, welche Rolle normale Mitglieder haben. Wähl sie bitte bei `mitglieder` aus."
        elif any(role and role.is_default() for role in (zusatzrolle, mitglieder)):
            error = "❌ @everyone geht hier nicht."
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        plan = channel_access.make_plan(where, wer, roles, zusatzrolle)
        embed = channel_access.describe(plan, where)
        if not (plan.change or plan.own):
            await interaction.response.send_message("❌ Hier kann ich nichts ändern.", embed=embed, ephemeral=True)
            return
        await interaction.response.send_message(embed=embed, view=AccessConfirm(plan), ephemeral=True)

    @rechte.autocomplete("wo")
    async def rechte_wo(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return [app_commands.Choice(name=label, value=value) for label, value in channel_access.suggestions(interaction.guild, current)]

    @app_commands.command(name="anzeigen", description="Zeigt, was auf diesem Server eingerichtet ist")
    async def anzeigen(self, interaction: discord.Interaction):
        cfg = get_guild_config(interaction.guild_id)

        def mention(section: str, key: str, prefix: str = "#") -> str:
            value = cfg.get_id(section, key)
            return f"<{prefix}{value}>" if value else "—"

        channels = [f"**{name}:** {mention(*target)}" for name, target in TEXT_CHANNELS.items()]
        channels += [
            f"**Regeln:** {mention('channels', 'rules_channel')}",
            f"**Mitgliederzahl:** {mention('channels', 'member_count_vc')}",
            f"**Tickets offen:** {mention('tickets', 'category_open')}",
            f"**Tickets Archiv:** {mention('tickets', 'category_closed')}",
            f"**Support-Warteraum:** {mention('support', 'waiting_room')} → {mention('support', 'ping_channel')}",
            f"**Bewerbungen:** {mention('applications', 'channel')}, Ping {mention('applications', 'ping_role', '@&')}",
            f"**Fraktionen:** {mention('factions', 'announce_channel')}, Liste {mention('factions', 'list_channel')}, Ping {mention('factions', 'ping_role', '@&')}",
            f"**Twitch:** {cfg.twitch.get('username') or '—'} → {mention('twitch', 'announce_channel')}",
            f"**AutoMod:** {'aus' if not cfg.automod_enabled else 'an, löscht auch fremde Einladungen' if cfg.automod_invites else 'an'}",
        ]
        roles = [f"**{name}:** {mention('roles', key, '@&')}" for name, key in ROLES.items()]

        embed = discord.Embed(title="⚙️ Bot-Einrichtung", color=discord.Color.blurple())
        embed.add_field(name="Funktionen", value="\n".join(channels), inline=False)
        embed.add_field(name="Rollen", value="\n".join(roles), inline=False)
        embed.add_field(name="Module (`/setup modul`)", inline=False, value="\n".join(
            f"{'🟢' if modules.is_enabled(interaction.guild_id, key) else '⚫'} {m.label}" for key, m in modules.MODULES.items()))
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Setup(bot))
