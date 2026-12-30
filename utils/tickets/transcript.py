# utils/tickets/transcript.py
"""Speichert den Verlauf eines Tickets als Textdatei im Log-Channel."""

import io
from zoneinfo import ZoneInfo

import discord
from utils.guild_config import get_log_channel_id
from utils.logger import guild_log
from utils.transcript_db import delete_transcript_entry, save_transcript_message

BERLIN = ZoneInfo("Europe/Berlin")
MAX_FILES = 25  # so viele Anhänge (Screenshots usw.) werden höchstens mitgesichert


def get_transcript_channel(guild: discord.Guild) -> discord.TextChannel | None:
    """Eigener Channel für Ticket-Verläufe, sonst der Mod-Log."""
    channel_id = get_log_channel_id(guild.id, "tickets") or get_log_channel_id(guild.id, "moderation")
    channel = guild.get_channel(channel_id)
    return channel if isinstance(channel, discord.TextChannel) else None


def _format_message(message: discord.Message) -> str:
    time = message.created_at.astimezone(BERLIN).strftime("%d.%m.%Y %H:%M")
    parts = [message.clean_content] if message.clean_content else []
    for embed in message.embeds:
        # Die Ticket-Beschreibung steht in einem Embed
        parts += [text for text in (embed.title, embed.description) if text]
    parts += [f"[Anhang: {file.filename}]" for file in message.attachments]
    return f"[{time}] {message.author} ({message.author.id}): " + "\n    ".join(parts)


async def _post(guild: discord.Guild, target: discord.TextChannel, sent: list[discord.Message], **kwargs):
    message = await target.send(allowed_mentions=discord.AllowedMentions.none(), **kwargs)
    sent.append(message)
    save_transcript_message(guild.id, target.id, message.id)


async def _undo(sent: list[discord.Message]):
    """Halbfertigen Verlauf wieder aus dem Log-Channel entfernen."""
    for message in sent:
        try:
            await message.delete()
        except discord.NotFound:
            pass
        except discord.HTTPException:
            continue  # bleibt vorgemerkt und wird nach Ablauf der Frist gelöscht
        delete_transcript_entry(message.id)


async def save_transcript(
    channel: discord.TextChannel,
    closed_by: discord.Member,
    owner_id: int | None,
    after_id: int | None = None,
) -> int | None:
    """
    Speichert den Verlauf samt Anhängen im Log-Channel.
    Mit after_id: nur ein Nachtrag mit den Nachrichten, die danach noch kamen.

    Rückgabe: ID der letzten gesicherten Nachricht – oder None, wenn etwas schiefging.
    Bei None darf das Ticket NICHT gelöscht werden.
    """
    guild = channel.guild
    target = get_transcript_channel(guild)
    if target is None:
        guild_log(guild.id).warning("[Tickets] Kein Log-Channel für Verläufe eingerichtet")
        return None

    sent: list[discord.Message] = []
    try:
        lines, attachments = [], []
        last_id = after_id or channel.id
        after = discord.Object(id=after_id) if after_id else None
        async for message in channel.history(limit=None, oldest_first=True, after=after):
            last_id = message.id
            if after_id and message.author.id == guild.me.id:
                continue  # eigene Hinweise ("wird gelöscht") brauchen keinen Nachtrag
            lines.append(_format_message(message))
            attachments += message.attachments

        if after_id and not lines:
            return last_id  # nichts Neues

        # Passt nicht alles rein, lieber gar nicht löschen
        if len(attachments) > MAX_FILES or any(a.size > guild.filesize_limit for a in attachments):
            guild_log(guild.id).warning(f"[Tickets] {channel.name}: zu viele oder zu große Anhänge für den Verlauf")
            return None

        title = "🗂 Nachtrag zum Ticket" if after_id else "🗂 Ticket geschlossen"
        embed = discord.Embed(title=title, color=discord.Color.blurple(), timestamp=discord.utils.utcnow())
        embed.add_field(name="Ticket", value=channel.name)
        embed.add_field(name="Erstellt von", value=f"<@{owner_id}>" if owner_id else "unbekannt")
        embed.add_field(name="Geschlossen von", value=closed_by.mention)
        embed.add_field(name="Nachrichten", value=str(len(lines)))

        text = io.BytesIO("\n".join(lines).encode("utf-8"))
        await _post(guild, target, sent, embed=embed, file=discord.File(text, filename=f"{channel.name}.txt"))

        # Anhänge neu hochladen: Mit dem Ticket-Channel verschwinden auch die Originale
        for attachment in attachments:
            await _post(guild, target, sent, content=f"📎 Anhang aus **{channel.name}**", file=await attachment.to_file())
        return last_id
    except Exception as e:
        # Bewusst alles abfangen: Bei JEDEM Fehler bleibt das Ticket erhalten
        guild_log(guild.id).error(f"[Tickets] Verlauf von {channel.name} konnte nicht gespeichert werden: {e}")
        await _undo(sent)
        return None
