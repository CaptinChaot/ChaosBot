"""
Willkommenstexte pro Server. Eingestellt mit /setup willkommen oder im Dashboard.
Gespeichert wird in guild_settings (welcome, texts), ein Text pro Zeile. Der Bot nimmt zufällig einen davon.
"""
import re

import discord

from utils.config import config

# Standard auf dem Hauptserver
MAIN_TEXTS = [
    "Herzlich Willkommen {mention}! Schön dich hier zu sehen 😊",
    "Hey {mention}, willkommen im Chaos! 🔥",
    "Willkommen {mention}! Lass den Spaß beginnen 🎉",
    "Na {mention}, bereit für Trouble? 😈",
    "Hallo {mention}! Schön, dass du da bist ❤️",
    "{mention} ist gerade dem Server beigetreten – alle Augen auf ihn! 👀",
    "Willkommen im Club, {mention}! 🍻",
]
# Standard auf allen anderen Servern
DEFAULT_TEXTS = [
    "Herzlich willkommen auf {server}, {mention}! 😊",
    "Hey {mention}, schön, dass du da bist! 👋",
    "Willkommen {mention}! Du bist Mitglied Nummer {anzahl} 🎉",
]

PLACEHOLDERS = ("mention", "name", "server", "anzahl", "zeile")
HELP = "{mention} = Person, {name} = nur der Name, {server} = Servername, {anzahl} = Mitgliederzahl, {zeile} = neue Zeile"
MAX_TEXTS = 20
MAX_LENGTH = 500
MAX_TOTAL = 4000  # mehr passt nicht in ein Discord-Formular


def default_texts(guild_id: int) -> list[str]:
    return MAIN_TEXTS if guild_id == config.guild_id else DEFAULT_TEXTS


def get_texts(guild_id: int, saved: str | None) -> list[str]:
    return saved.split("\n") if saved else default_texts(guild_id)


def parse_texts(text: str) -> tuple[str | None, str | None]:
    """(Wert für die Datenbank, Fehler). Leer = Standardtexte."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) > MAX_TEXTS:
        return None, f"Höchstens {MAX_TEXTS} Texte, also {MAX_TEXTS} Zeilen."
    if any(len(line) > MAX_LENGTH for line in lines) or len("\n".join(lines)) > MAX_TOTAL:
        return None, f"Zu lang. Jeder Text darf höchstens {MAX_LENGTH} Zeichen haben, alle zusammen {MAX_TOTAL}."
    unknown = [name for line in lines for name in re.findall(r"\{([^{}]*)\}", line) if name not in PLACEHOLDERS]
    if unknown:
        return None, f"{{{unknown[0][:30]}}} kenne ich nicht. Möglich sind: {', '.join(f'{{{p}}}' for p in PLACEHOLDERS)}"
    return "\n".join(lines) or None, None


def render(text: str, member: discord.Member) -> str:
    """Setzt Platzhalter ein und macht aus #regeln einen klickbaren Channel."""
    guild = member.guild
    channels = {channel.name.lower(): channel.mention for channel in guild.text_channels}
    if channels:
        # Längste Namen zuerst, sonst würde aus #regeln-rp der Channel #regeln
        names = "|".join(re.escape(name) for name in sorted(channels, key=len, reverse=True))
        text = re.sub(rf"(?<!<)#({names})(?![\w-])", lambda m: channels[m[1].lower()], text, flags=re.IGNORECASE)
    values = {
        "mention": member.mention,
        "name": discord.utils.escape_markdown(member.display_name),
        "server": discord.utils.escape_markdown(guild.name),
        "anzahl": str(guild.member_count),
        "zeile": "\n",
    }
    # Alles in einem Durchgang: Heißt jemand "{server}", wird sein Name nicht nochmal ersetzt
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m[1], m[0]), text)
