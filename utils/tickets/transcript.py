# utils/tickets/transcript.py
"""Speichert den Verlauf eines Tickets als Textdatei im Log-Channel."""

import io
from zoneinfo import ZoneInfo

import discord
from utils.guild_config import get_log_channel_id
from utils.logger import guild_log
from utils.transcript_db import save_transcript_message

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


async def save_transcript(channel: discord.TextChannel, closed_by: discord.Member, owner_id: int | None) -> bool:
    """True = Verlauf samt Anhängen ist sicher im Log-Channel. Nur dann darf das Ticket gelöscht werden."""
    guild = channel.guild
    target = get_transcript_channel(guild)
    if target is None:
        guild_log(guild.id).warning("[Tickets] Kein Log-Channel für Verläufe eingerichtet")
        return False

    try:
        lines, attachments = [], []
        async for message in channel.history(limit=None, oldest_first=True):
            lines.append(_format_message(message))
            attachments += message.attachments

        # Passt nicht alles rein, lieber gar nicht löschen
        if len(attachments) > MAX_FILES or any(a.size > guild.filesize_limit for a in attachments):
            guild_log(guild.id).warning(f"[Tickets] {channel.name}: zu viele oder zu große Anhänge für den Verlauf")
            return False

        embed = discord.Embed(title="🗂 Ticket geschlossen", color=discord.Color.blurple(), timestamp=discord.utils.utcnow())
        embed.add_field(name="Ticket", value=channel.name)
        embed.add_field(name="Erstellt von", value=f"<@{owner_id}>" if owner_id else "unbekannt")
        embed.add_field(name="Geschlossen von", value=closed_by.mention)
        embed.add_field(name="Nachrichten", value=str(len(lines)))

        transcript = io.BytesIO("\n".join(lines).encode("utf-8"))
        sent = await target.send(embed=embed, file=discord.File(transcript, filename=f"{channel.name}.txt"))
        save_transcript_message(guild.id, target.id, sent.id)

        # Anhänge neu hochladen: Mit dem Ticket-Channel verschwinden auch die Originale
        for attachment in attachments:
            sent = await target.send(
                content=f"📎 Anhang aus **{channel.name}**",
                file=await attachment.to_file(),
                allowed_mentions=discord.AllowedMentions.none()
            )
            save_transcript_message(guild.id, target.id, sent.id)
        return True
    except Exception as e:
        # Bewusst alles abfangen: Bei JEDEM Fehler bleibt das Ticket erhalten
        guild_log(guild.id).error(f"[Tickets] Verlauf von {channel.name} konnte nicht gespeichert werden: {e}")
        return False
