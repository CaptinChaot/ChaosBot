import discord
from utils.warnings_db import (
    get_user_status,
    save_timeout,
    clear_timeout,
    clear_ban,
)

async def sync_user_state(
    guild: discord.Guild,
    member: discord.Member
) -> list[str]:
    """
    Synchronisiert DB <-> Discord.
    Returns: Liste der durchgeführten Aktionen (Strings)
    """
    actions = []
    status = get_user_status(guild.id, member.id)

    # ---- TIMEOUT ----
    db_timeout = status["timeout_until"]
    discord_timeout = member.is_timed_out()

    # Discord hat recht: Ist dort kein Timeout aktiv, wurde er aufgehoben oder ist abgelaufen.
    # (Verlassen und neu beitreten umgeht einen Timeout nicht, Discord behält ihn.)
    if db_timeout and not discord_timeout:
        clear_timeout(guild.id, member.id)  # normale Funktion → kein await
        actions.append("Aufgehobenen oder abgelaufenen Timeout aus DB gelöscht")
    # Discord -> DB
    if discord_timeout and not db_timeout:
        save_timeout(guild.id, member.id, member.timed_out_until)
        actions.append("Timeout aus Discord in DB gespeichert")

    # ---- BAN ----
    if status["active_ban"]:
        try:
            await guild.fetch_ban(member)
        except discord.NotFound:
            # Wer auf dem Server ist, kann nicht gebannt sein: Der Bann wurde also von Hand
            # aufgehoben (z.B. während der Bot offline war). Discord hat recht, nicht die DB.
            clear_ban(guild.id, member.id)
            actions.append("Aufgehobenen Bann aus DB gelöscht")

    return actions
