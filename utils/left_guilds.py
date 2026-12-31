"""Löscht alle Daten von Servern, auf denen der Bot nicht mehr ist (Datenschutz)."""
from utils import application_db, birthday_db, faction_db, giveaway_db, guild_settings_db, member_log_db, transcript_db, warnings_db
from utils.config import config
from utils.guild_config import clear_cache

# (Verbindung, Tabelle) – jede Tabelle hier hat eine Spalte guild_id
GUILD_TABLES = [
    (birthday_db.get_connection, "birthdays"),
    (guild_settings_db.get_connection, "guild_settings"),
    (member_log_db.get_connection, "member_log"),
    (transcript_db.get_connection, "transcripts"),
    (transcript_db.get_connection, "ticket_numbers"),
    (warnings_db.get_connection, "warnings"),
    (warnings_db.get_connection, "punishments"),
    (giveaway_db.get_connection, "giveaways"),
    (faction_db.get_connection, "factions"),
    (application_db.get_connection, "applications"),
]


def init_left_guilds():
    with guild_settings_db.get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS left_guilds (
                guild_id INTEGER PRIMARY KEY,
                left_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)


def _known_guild_ids() -> set[int]:
    ids = set()
    for connect, table in GUILD_TABLES:
        with connect() as conn:
            ids |= {row[0] for row in conn.execute(f"SELECT DISTINCT guild_id FROM {table}")}
    return ids


def cleanup_left_guilds(current_ids: set[int], days: int) -> list[int]:
    """
    Vergleicht die Datenbank mit den aktuellen Servern. Fehlt einer zum ersten Mal, startet die Frist.
    Ist der Bot vorher wieder da, wird sie zurückgesetzt. Rückgabe: IDs der gelöschten Server.
    """
    if not current_ids:
        return []  # sieht nach Verbindungsproblem aus, nicht nach "überall rausgeworfen"

    # Der Hauptserver wird nie automatisch gelöscht
    missing = _known_guild_ids() - current_ids - {config.guild_id}

    with guild_settings_db.get_connection() as conn:
        conn.executemany("DELETE FROM left_guilds WHERE guild_id = ?", [(g,) for g in current_ids])
        conn.executemany("INSERT OR IGNORE INTO left_guilds (guild_id) VALUES (?)", [(g,) for g in missing])
        expired = [row[0] for row in conn.execute(
            "SELECT guild_id FROM left_guilds WHERE datetime(left_at) < datetime('now', ?)", (f"-{days} days",)
        )]

    for guild_id in expired:
        with giveaway_db.get_connection() as conn:
            conn.execute(
                "DELETE FROM giveaway_entries WHERE giveaway_id IN (SELECT id FROM giveaways WHERE guild_id = ?)",
                (guild_id,)
            )
        for connect, table in GUILD_TABLES:
            with connect() as conn:
                conn.execute(f"DELETE FROM {table} WHERE guild_id = ?", (guild_id,))
        with guild_settings_db.get_connection() as conn:
            conn.execute("DELETE FROM left_guilds WHERE guild_id = ?", (guild_id,))
        clear_cache(guild_id)
    return expired
