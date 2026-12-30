# utils/tickets/manager.py

import asyncio
import re

import discord
from utils.config import config
from utils.guild_config import get_guild_config, get_log_channel_id
from utils.permissions import get_user_perm_level, PermLevel
from utils.logger import log_to_channel, guild_log
from utils.tickets.constants import TICKET_TYPES
from utils.tickets.transcript import save_transcript
from utils.transcript_db import next_ticket_number


# ==================================================
# Helpers
# ==================================================

def _ticket_category(guild: discord.Guild, key: str) -> discord.CategoryChannel | None:
    """Kategorie DIESES Servers. key: "category_open" oder "category_closed"."""
    category = guild.get_channel(get_guild_config(guild.id).get_id("tickets", key))
    return category if isinstance(category, discord.CategoryChannel) else None


def tickets_ready(guild: discord.Guild) -> bool:
    """Sind auf diesem Server beide Ticket-Kategorien eingerichtet?"""
    return all(_ticket_category(guild, key) for key in ("category_open", "category_closed"))


def _is_support_plus(member: discord.Member) -> bool:
    level = get_user_perm_level(member)
    guild_log(member.guild.id).debug(f"PermLevel von {member} ({member.id}): {level}")
    return level >= PermLevel.SUPPORT


async def _get_ticket_owner(channel: discord.TextChannel) -> discord.Member | None:
    """
    Holt den Ticket-Ersteller aus dem Topic.
    Verwendet fetch_member (API-Call), damit auch nicht-gecachte User gefunden werden.
    """
    if not channel.topic:
        guild_log(channel.guild.id).warning(f"Channel {channel.id} hat kein Topic!")
        return None

    topic = channel.topic.strip()
    guild_log(channel.guild.id).debug(f"Ticket-Topic: '{topic}'")

    for part in topic.split("|"):
        part = part.strip()
        if part.lower().startswith("user:"):
            try:
                user_id_str = part[5:].strip()
                user_id = int(''.join(filter(str.isdigit, user_id_str)))  # nur Zahlen nehmen
                guild_log(channel.guild.id).debug(f"Versuche Member zu finden: {user_id}")

                member = await channel.guild.fetch_member(user_id)  # API-Call statt Cache
                guild_log(channel.guild.id).debug(f"Member gefunden: {member.name} ({member.id})")
                return member

            except discord.NotFound:
                guild_log(channel.guild.id).warning(f"User-ID {user_id} existiert nicht mehr auf dem Server")
            except (ValueError, IndexError, discord.HTTPException) as e:
                guild_log(channel.guild.id).error(f"Fehler beim Parsen/Fetchen von User-ID in Topic '{topic}': {e}")

    guild_log(channel.guild.id).warning(f"Kein gültiger User in Topic gefunden: '{topic}'")
    return None


# ==================================================
# Ticket Limits (NEU)
# ==================================================

async def _count_open_tickets(guild: discord.Guild, user_id: int) -> int:
    category = _ticket_category(guild, "category_open")
    if not category:
        return 0

    count = 0
    for channel in category.channels:
        if channel.topic and f"user:{user_id}" in channel.topic.lower():
            count += 1
    return count

async def _has_ticket_of_type(guild: discord.Guild, user_id: int, ticket_type: str) -> bool:
    category = _ticket_category(guild, "category_open")
    if not category:
        return False

    for channel in category.channels:
        if channel.topic:
            topic = channel.topic.lower()
            if f"user:{user_id}" in topic and f"type:{ticket_type.lower()}" in topic:
                return True
    return False


# ==================================================
# Ticket erstellen
# ==================================================

async def create_ticket_channel(
    *,
    bot: discord.Client,
    guild: discord.Guild,
    user: discord.Member,
    ticket_type: str,
    description: str,
):
    category = _ticket_category(guild, "category_open")
    if not category:
        raise RuntimeError("Ticket-Kategorie nicht gefunden – bitte /setup tickets ausführen")
    # ============================
    # LIMIT-PRÜFUNG (NEU)
    # ============================

    max_open = config.tickets.get("max_open_per_user", 3)

    existing = await _count_open_tickets(guild, user.id)
    if existing >= max_open:
        guild_log(guild.id).info(f"Ticket-Limit erreicht für {user} ({existing}/{max_open})")
        return None
    

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
    }

    # Support-Rollen
    guild_cfg = get_guild_config(guild.id)
    for role_name in ["supporter", "moderator", "admin", "dev", "co_owner", "owner"]:
        role_id = guild_cfg.get_id("roles", role_name)
        if role_id:
            role = guild.get_role(role_id)
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True
                )

    # Bot selbst
    bot_member = guild.me or guild.get_member(bot.user.id)
    if bot_member:
        overwrites[bot_member] = discord.PermissionOverwrite(
            # Kein manage_permissions: Das dürfen nur Bots mit Administrator setzen,
            # ohne Administrator würde sonst jedes Ticket mit "Forbidden" scheitern.
            view_channel=True, send_messages=True, embed_links=True, read_message_history=True,
            manage_channels=True, manage_messages=True
        )

    ticket_number = next_ticket_number(guild.id)
    channel_name = f"{ticket_type}-{user.name}-{ticket_number}".lower()[:90]
    topic = f"OPEN | User:{user.id} | Type:{ticket_type}"

    channel = await guild.create_text_channel(
        name=channel_name,
        category=category,
        overwrites=overwrites,
        topic=topic,
        reason=f"Ticket erstellt von {user}",
    )

    # Topic nochmal sicher setzen
    if channel.topic != topic:
        await channel.edit(topic=topic)

    label = TICKET_TYPES.get(ticket_type, {}).get("label", ticket_type)

    embed = discord.Embed(
        title="🎫 Neues Ticket",
        description=f"**Typ:** {label}\n**User:** {user.mention}\n\n**Beschreibung:**\n{description}",
        color=discord.Color.blurple(),
        timestamp=discord.utils.utcnow()
    )

    await channel.send(content=user.mention, embed=embed)

    await log_to_channel(
        bot,
        get_log_channel_id(guild.id, "moderation"),
        "🎫 Ticket erstellt",
        f"**User:** {user} ({user.id})\n**Channel:** {channel.mention}\n**Typ:** {ticket_type}",
    )

    return channel


async def post_ticket_files(channel: discord.TextChannel, files: list[discord.Attachment]):
    """Dateien aus dem Formular ins Ticket posten. Fehler dürfen das Ticket nicht verhindern."""
    failed = []
    for file in files:
        try:
            await channel.send(file=await file.to_file())
        except Exception as e:
            guild_log(channel.guild.id).warning(f"[Tickets] {channel.name}: Datei {file.filename} nicht übernommen: {e}")
            failed.append(file.filename)
    if failed:
        names = ", ".join(discord.utils.escape_markdown(name) for name in failed)[:1500]
        await channel.send(f"⚠️ Diese Dateien konnte ich nicht übernehmen: {names}\nBitte schick sie direkt hier in den Chat.")


# ==================================================
# Ticket claimen
# ==================================================

async def claim_ticket(
    *,
    bot: discord.Client,
    channel: discord.TextChannel,
    claimer: discord.Member,
):
    
    level = get_user_perm_level(claimer)
    guild_log(channel.guild.id).debug(f"Claim-Versuch von {claimer} in ({claimer.id}) – Level: {level}")
    if level < PermLevel.SUPPORT:
        guild_log(channel.guild.id).info(f"Claim abgelehnt – unzureichende Berechtigung (Level {level})")
        await channel.send("❌ Du hast keine Berechtigung zum Claimen.", delete_after=15)
        return False
    
    owner = await _get_ticket_owner(channel)   # ← jetzt async!
    # ID aus dem Topic behalten, auch wenn der Ersteller gerade nicht auffindbar ist
    owner_id = _owner_id_from_topic(channel) or "unbekannt"

    if not owner:
        guild_log(channel.guild.id).warning(f"Ticket-Owner nicht gefunden – Claim trotzdem durchgeführt")
        await channel.send("⚠️ Ticket-Owner nicht gefunden – Claim trotzdem durchgeführt.")

    try:
        await channel.edit(
            topic=f"CLAIMED | User:{owner_id} | ClaimedBy:{claimer.id}",
            reason=f"Ticket geclaimed von {claimer}",
        )

        await channel.send(f"🖐 **Ticket geclaimed von {claimer.mention}**")

        await log_to_channel(
            bot,
            get_log_channel_id(channel.guild.id, "moderation"),
            "🖐 Ticket geclaimed",
            f"**Channel:** {channel.mention}\n**Claimer:** {claimer}\n**Owner:** {owner or 'unbekannt'}",
        )
        return True
    except Exception as e:
        guild_log(channel.guild.id).exception(f"Fehler beim Claimen: {e}")
        await channel.send(f"❌ Fehler beim Claimen: {str(e)[:100]}", delete_after=30)
        return False
        


# ==================================================
# Ticket schließen
# ==================================================

# Tickets, die gerade geschlossen werden: Channel-ID → letzte gesicherte Nachricht.
# Schützt vor Doppelklicks und zeigt delete_ticket, ob danach noch etwas geschrieben wurde.
_closing: dict[int, int] = {}


async def close_ticket(
    *,
    bot: discord.Client,
    channel: discord.TextChannel,
    closed_by: discord.Member,
) -> str | None:
    """
    Schließt ein Ticket. Rückgabe:
      "saved"    → Verlauf liegt im Log-Channel, der Channel kann gelöscht werden (delete_ticket)
      "busy"     → wird gerade schon geschlossen (Doppelklick)
      "archived" → Verlauf ließ sich nicht speichern, Ticket wurde stattdessen ins Archiv verschoben
      None       → nichts passiert
    """
    level = get_user_perm_level(closed_by)
    if level < PermLevel.SUPPORT:
        guild_log(channel.guild.id).info(f"Schließen abgelehnt – unzureichende Berechtigung (Level {level})")
        await channel.send("❌ Du hast keine Berechtigung zum Schließen.", delete_after=15)
        return None

    if channel.id in _closing:
        return "busy"
    _closing[channel.id] = 0

    last_id = None
    try:
        last_id = await save_transcript(channel, closed_by, _owner_id_from_topic(channel))
        if last_id is not None:
            _closing[channel.id] = last_id
            guild_log(channel.guild.id).info(f"[Tickets] {channel.name} geschlossen von {closed_by}")
            return "saved"
        return "archived" if await _move_to_archive(bot=bot, channel=channel, closed_by=closed_by) else None
    finally:
        if last_id is None:
            _closing.pop(channel.id, None)


def _owner_id_from_topic(channel: discord.TextChannel) -> int | None:
    """Auch wenn der Ersteller den Server schon verlassen hat."""
    match = re.search(r"user:\s*(\d+)", channel.topic or "", re.IGNORECASE)
    return int(match[1]) if match else None


async def _lock(channel: discord.TextChannel):
    """Niemand außer dem Bot (und Server-Admins) kann mehr schreiben."""
    overwrites = channel.overwrites
    for target, overwrite in overwrites.items():
        if target.id != channel.guild.me.id:
            overwrite.send_messages = False
    await channel.edit(overwrites=overwrites, reason="Ticket wird geschlossen")


async def _save_late_messages(channel: discord.TextChannel, closed_by: discord.Member) -> bool:
    """
    Sichert alles, was nach dem ersten Verlauf noch geschrieben wurde. Wiederholt das, bis nichts
    Neues mehr da ist: Auch während des Hochladens kann noch jemand schreiben (z.B. Admins trotz Sperre).
    """
    last_id = _closing.get(channel.id) or channel.id
    for _ in range(5):
        newest = await save_transcript(channel, closed_by, _owner_id_from_topic(channel), after_id=last_id)
        if newest is None:
            return False
        if newest == last_id:
            return True  # nichts Neues mehr → jetzt darf gelöscht werden
        last_id = newest
    return False  # da schreibt jemand ununterbrochen, dann lieber offen lassen


async def _reopen(channel: discord.TextChannel, overwrites: dict):
    """Schließen hat nicht geklappt → Sperre wieder aufheben."""
    try:
        await channel.edit(overwrites=overwrites, reason="Schließen abgebrochen")
        await channel.send("⚠️ Das Ticket konnte nicht geschlossen werden und bleibt offen. Bitte nochmal versuchen.")
    except discord.HTTPException as e:
        guild_log(channel.guild.id).error(f"[Tickets] {channel.name} konnte nicht entsperrt werden: {e}")


async def delete_ticket(channel: discord.TextChannel, closed_by: discord.Member):
    """Löscht den Channel. Nur aufrufen, wenn close_ticket "saved" geliefert hat."""
    before_lock = channel.overwrites
    gone = False
    try:
        try:
            await _lock(channel)
        except discord.HTTPException as e:
            # Kein Abbruch: _save_late_messages fängt neue Nachrichten trotzdem ab
            guild_log(channel.guild.id).warning(f"[Tickets] {channel.name} konnte nicht gesperrt werden: {e}")

        await channel.send("🔒 **Ticket geschlossen.** Dieser Channel wird in 5 Sekunden gelöscht.")
        await asyncio.sleep(5)

        if await _save_late_messages(channel, closed_by):
            await channel.delete(reason=f"Ticket geschlossen von {closed_by}")
            gone = True
    except discord.NotFound:
        gone = True  # schon von Hand gelöscht
    except discord.HTTPException as e:
        guild_log(channel.guild.id).error(f"[Tickets] {channel.name} konnte nicht gelöscht werden: {e}")
    finally:
        if not gone:
            await _reopen(channel, before_lock)
        _closing.pop(channel.id, None)


async def _move_to_archive(
    *,
    bot: discord.Client,
    channel: discord.TextChannel,
    closed_by: discord.Member,
) -> bool:
    """Notlösung, wenn der Verlauf nicht gespeichert werden konnte."""
    archive_category = _ticket_category(channel.guild, "category_closed")
    if not archive_category:
        raise RuntimeError("Ticket-Archiv nicht gefunden – bitte /setup tickets ausführen")

    overwrites = channel.overwrites.copy()
    owner_id = _owner_id_from_topic(channel)

    if config.tickets.get("archive", {}).get("hide_from_user", True):
        # Über die ID statt über das Mitglied: klappt auch, wenn Discord den User gerade nicht liefert
        for target in list(overwrites):
            if target.id == owner_id:
                overwrites[target] = discord.PermissionOverwrite(view_channel=False)
    try:
        await channel.edit(
            category=archive_category,
            overwrites=overwrites,
            topic=f"ARCHIVED |User:{owner_id or 'unbekannt'} | ClosedBy:{closed_by.id}",
         reason=f"Ticket archiviert von {closed_by}",
        )

        await channel.send("🗂 **Ticket wurde archiviert.**")

        await log_to_channel(
            bot,
            get_log_channel_id(channel.guild.id, "moderation"),
            "🗂 Ticket archiviert",
            f"**Channel:** {channel.mention}\n**Closed by:** {closed_by}",
        )
        return True
    except Exception as e:
        guild_log(channel.guild.id).exception(f"Fehler beim Archivieren: {e}")
        await channel.send(f"❌ Fehler beim Archivieren: {str(e)[:100]}", delete_after=30)
        return False