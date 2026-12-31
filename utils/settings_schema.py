"""
Alle Bot-Einstellungen eines Servers, die man im Dashboard ändern kann.

Das Dashboard baut seine Seite aus GROUPS. Eine neue Einstellung muss also nur hier dazu.
Gespeichert wird in guild_settings (section, key), genau wie bei den /setup-Befehlen.
"""
import json
import re
from dataclasses import dataclass, field

import discord

from utils import modules, welcome_texts
from utils.config import config
from utils.guild_config import get_guild_config, update_setting
from utils.logger import guild_log
from utils.permissions import PermLevel, get_user_perm_level

# Name in den /setup-Befehlen → (section, key)
TEXT_CHANNELS = {
    "Willkommen": ("channels", "welcome_channel"),
    "Mod-Log": ("log_channels", "moderation"),
    "Bot-Log": ("log_channels", "bot"),
    "Geburtstage": ("birthday", "channel_id"),
    "Ticket-Verlauf": ("log_channels", "tickets"),
}

ROLES = {
    "Owner": "owner",
    "Co-Owner": "co_owner",
    "Admin": "admin",
    "Moderator": "moderator",
    "Supporter": "supporter",
    "Mitglied 1": "member_1",
    "Mitglied 2": "member_2",
    "Mitglied 3": "member_3",
    "Mitglied 4": "member_4",
}


@dataclass
class Field:
    section: str
    key: str
    label: str
    type: str                 # text (Textchannel), voice, category, role, string, positions, lines
    private: bool = False     # Channel darf nicht für alle sichtbar sein

    @property
    def id(self) -> str:
        return f"{self.section}.{self.key}"


@dataclass
class Group:
    title: str
    hint: str
    fields: list[Field] = field(default_factory=list)
    module: str | None = None  # gehört zu diesem Modul


GROUPS = [
    Group("Channels", "Wo der Bot hinschreibt.", [Field(*target, name, "text") for name, target in TEXT_CHANNELS.items()]),
    Group("Willkommensnachricht", f"Kommt in den Channel „Willkommen“. Ein Text pro Zeile, der Bot nimmt zufällig einen. "
          f"{welcome_texts.HELP}. #channelname wird anklickbar.", [
        Field("welcome", "texts", "Texte (leer = Standardtexte)", "lines"),
    ]),
    Group("Tickets", "Kategorien für offene und archivierte Tickets. Das Panel schickst du mit /send_ticket_panel.", [
        Field("tickets", "category_open", "Offene Tickets", "category"),
        Field("tickets", "category_closed", "Archiv", "category"),
    ]),
    Group("Support-Warteraum", "Wer im Warteraum sitzt, wird dem Team gemeldet.", [
        Field("support", "waiting_room", "Warteraum", "voice"),
        Field("support", "ping_channel", "Ping-Channel", "text"),
    ]),
    Group("Bewerbungen", "Den Bewerben-Knopf schickst du mit /bewerbung panel.", [
        Field("applications", "channel", "Channel für Bewerbungen (nur fürs Team)", "text", private=True),
        Field("applications", "positions", "Stellen, mit Komma getrennt", "positions"),
        Field("applications", "ping_role", "Ping bei neuen Bewerbungen", "role"),
    ], module="bewerbungen"),
    Group("Fraktionen", "Anlegen kannst du sie mit /fraktion erstellen.", [
        Field("factions", "announce_channel", "Ankündigungen", "text"),
        Field("factions", "list_channel", "Fraktionsliste (aktualisiert sich selbst)", "text"),
        Field("factions", "ping_role", "Ping bei neuen Fraktionen", "role"),
    ], module="fraktionen"),
    Group("Twitch", "Kündigt an, wenn der Kanal live geht.", [
        Field("twitch", "username", "Twitch-Name", "string"),
        Field("twitch", "announce_channel", "Channel", "text"),
        Field("twitch", "announce_role", "Ping", "role"),
    ]),
    Group("Rollen", "Welche Rolle welches Bot-Level hat. Wer Admin beim Bot ist, darf auch kicken und bannen.",
          [Field("roles", key, name, "role") for name, key in ROLES.items()]),
]
FIELDS = {f.id: f for group in GROUPS for f in group.fields}
CHANNEL_TYPES = {"text": discord.TextChannel, "voice": discord.VoiceChannel, "category": discord.CategoryChannel}


def may_configure(member: discord.Member) -> bool:
    """Darf diese Person den Bot auf ihrem Server einrichten? Gilt für /setup und fürs Dashboard."""
    if member.guild.id == config.guild_id:
        # Hauptserver: nur Owner. Sonst könnte sich ein Admin selbst zum Bot-Owner machen.
        return member.id == member.guild.owner_id or get_user_perm_level(member) >= PermLevel.OWNER
    return member.guild_permissions.administrator or member.id == member.guild.owner_id


def parse_positions(text: str) -> tuple[list[str], str | None]:
    """(Stellen, Fehler). Doppelte fliegen raus, die erste Schreibweise und die Reihenfolge bleiben."""
    unique = {}
    for part in text.split(","):
        if name := " ".join(part.split()):
            unique.setdefault(name.lower(), name)
    positions = list(unique.values())
    if not positions or len(positions) > 10 or any(len(p) > 30 for p in positions):
        return [], "Bitte 1 bis 10 Stellen angeben, jede höchstens 30 Zeichen lang."
    return positions, None


# Feld, an dem der Hinweis steht: (gepingte Rolle, Channel, in dem gepingt wird)
PINGS = {
    "support.ping_channel": (("roles", "supporter"), ("support", "ping_channel")),
    "applications.ping_role": (("applications", "ping_role"), ("applications", "channel")),
    "factions.ping_role": (("factions", "ping_role"), ("factions", "announce_channel")),
    "twitch.announce_role": (("twitch", "announce_role"), ("twitch", "announce_channel")),
}


def can_ping(role: discord.Role, channel) -> bool:
    """Ohne dieses Recht steht die Erwähnung zwar da, aber niemand bekommt eine Benachrichtigung."""
    return role.mentionable or channel.permissions_for(role.guild.me).mention_everyone


def ping_hint(name: str) -> str:
    """name: im Discord-Chat role.mention, im Dashboard @Rollenname"""
    return f"⚠️ Ich darf {name} nicht pingen. Gib meiner Bot-Rolle das Recht „@everyone, @here und alle Rollen erwähnen“."


def _hint(guild: discord.Guild, cfg, f: Field) -> str:
    if f.id not in PINGS:
        return ""
    role_setting, channel_setting = PINGS[f.id]
    role, channel = guild.get_role(cfg.get_id(*role_setting)), guild.get_channel(cfg.get_id(*channel_setting))
    if channel is None:
        return ""
    if role is None:
        return "⚠️ Es gibt noch keine Supporter-Rolle, also wird niemand gepingt. Stell sie unten bei „Rollen“ ein." if f.id == "support.ping_channel" else ""
    return "" if can_ping(role, channel) else ping_hint(f"@{role.name}")


# ---------- Lesen ----------

def _value(cfg, f: Field) -> str:
    raw = cfg._section(f.section).get(f.key)
    if f.type == "positions":
        try:
            return ", ".join(json.loads(raw or "[]"))
        except ValueError:
            return ""
    if f.type in ("string", "lines"):
        return raw or ""
    return str(cfg.get_id(f.section, f.key) or "")


def export(guild: discord.Guild) -> dict:
    """Alles, was die Einstellungs-Seite braucht. IDs als Text, weil JavaScript so große Zahlen rundet."""
    cfg = get_guild_config(guild.id)
    by_name = lambda channels: [
        {"id": str(c.id), "name": c.name, "group": c.category.name if getattr(c, "category", None) else ""} for c in channels]
    return {
        "modules": [{"key": key, "label": m.label, "on": modules.is_enabled(guild.id, key),
                     "commands": [f"/{name}" for name in m.commands]} for key, m in modules.MODULES.items()],
        # Auf dem Hauptserver steht AutoMod in der config.yaml
        "automod": None if guild.id == config.guild_id else cfg.automod_enabled,
        "automod_invites": cfg.automod_invites,
        "groups": [{"title": g.title, "hint": g.hint, "module": g.module, "fields": [
            {"id": f.id, "label": f.label, "type": f.type, "value": _value(cfg, f), "hint": _hint(guild, cfg, f),
             "placeholder": "\n".join(welcome_texts.default_texts(guild.id)) if f.type == "lines" else ""} for f in g.fields]} for g in GROUPS],
        "options": {
            "text": by_name(guild.text_channels),
            "voice": by_name(guild.voice_channels),
            "category": by_name(guild.categories),
            "role": [{"id": str(r.id), "name": r.name, "group": ""} for r in reversed(guild.roles) if not r.is_default() and not r.managed],
        },
    }


# ---------- Prüfen und Speichern ----------

def log_value(value) -> str:
    """Eine Einstellung = eine Zeile im Log"""
    return " | ".join(str(value).splitlines())


def _check(guild: discord.Guild, f: Field, value: str) -> tuple[str | int | None, str | None]:
    """(Wert für die Datenbank, Fehler). Leerer Wert = ausschalten."""
    value = value.strip()
    if not value:
        return None, None
    if f.type == "string":
        if not re.fullmatch(r"[A-Za-z0-9_]{3,25}", value):
            return None, "Nur den Twitch-Namen angeben, keinen Link."
        return value.lower(), None
    if f.type == "positions":
        positions, error = parse_positions(value)
        return json.dumps(positions, ensure_ascii=False), error
    if f.type == "lines":
        return welcome_texts.parse_texts(value)
    if not re.fullmatch(r"[0-9]{1,20}", value):  # isdigit() würde auch "²" durchlassen
        return None, "Ungültige Auswahl."

    if f.type == "role":
        role = guild.get_role(int(value))
        if role is None or role.is_default():
            return None, "Diese Rolle gibt es nicht mehr."
        return role.id, None

    channel = guild.get_channel(int(value))
    if not isinstance(channel, CHANNEL_TYPES[f.type]):
        return None, "Diesen Channel gibt es nicht mehr."
    perms = channel.permissions_for(guild.me)
    if not perms.view_channel:
        return None, "Den kann ich nicht sehen. Gib mir dort „Kanal ansehen“."
    if f.type == "text" and not (perms.send_messages and perms.embed_links and perms.attach_files and perms.read_message_history):
        return None, "Dort fehlen mir Rechte: Nachrichten senden, Links einbetten, Dateien anhängen, Verlauf anzeigen."
    if f.private and channel.permissions_for(guild.default_role).view_channel:
        return None, "Den kann jeder sehen. Bewerbungen sind privat, bitte nimm einen Channel nur fürs Team."
    return channel.id, None


def validate(guild: discord.Guild, changes: dict[str, str]) -> tuple[dict[str, str | int | None], dict[str, str]]:
    """(geprüfte Werte, Fehler pro Feld)"""
    values, errors = {}, {}
    for field_id, value in changes.items():
        f = FIELDS.get(field_id)
        if f is None or not isinstance(value, str) or len(value) > (6000 if f.type == "lines" else 400):
            errors[field_id] = "Ungültige Eingabe."
            continue
        values[field_id], error = _check(guild, f, value)
        if error:
            errors[field_id] = error

    # Paare, die nicht gleich sein dürfen: mit den neuen UND den schon gespeicherten Werten vergleichen
    cfg = get_guild_config(guild.id)
    current = lambda field_id: values[field_id] if field_id in values else cfg.get_id(*field_id.split("."))
    for first, second, text in (
        ("tickets.category_open", "tickets.category_closed", "Bitte zwei verschiedene Kategorien nehmen."),
        ("factions.announce_channel", "factions.list_channel", "Bitte zwei verschiedene Channels nehmen."),
    ):
        if (first in values or second in values) and current(first) and current(first) == current(second):
            errors.setdefault(second if second in values else first, text)
    return values, errors


async def save(bot, guild: discord.Guild, author: discord.Member, values: dict, module_states: dict[str, bool], automod: bool | None, automod_invites: bool | None):
    """Speichert geprüfte Werte und erledigt, was dazugehört. Muss im Event-Loop vom Bot laufen."""
    log = lambda what: guild_log(guild.id).info(f"SETUP (Dashboard) | {guild.name} | {author} | {what}")
    if "factions.list_channel" in values and values["factions.list_channel"] != get_guild_config(guild.id).get_id("factions", "list_channel"):
        update_setting(guild.id, "factions", "list_message", None)  # anderer Channel → dort neue Nachricht
    for field_id, value in values.items():
        section, key = field_id.split(".")
        update_setting(guild.id, section, key, value)
        log(f"{field_id} = {log_value(value)}")
    if automod is not None:
        update_setting(guild.id, "automod", "enabled", "1" if automod else "0")
        log(f"automod.enabled = {automod}")
    if automod_invites is not None:
        update_setting(guild.id, "automod", "invites", "1" if automod_invites else "0")
        log(f"automod.invites = {automod_invites}")
    for key, on in module_states.items():
        update_setting(guild.id, "modules", key, "1" if on else "0")
        log(f"Modul {key} = {on}")
    await modules.sync(bot, guild.id)
    if "factions.list_channel" in values and (cog := bot.get_cog("Factions")):
        await cog.refresh_list(guild)
