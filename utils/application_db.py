"""Offene Bewerbungen. Nach der Entscheidung wird die Zeile gelöscht, der Bot merkt sich also keine alten Bewerbungen."""
import sqlite3
from pathlib import Path

DB_PATH = Path("data/applications.db")


def get_connection():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(DB_PATH)


def init_application_db():
    with get_connection() as conn:
        # Primärschlüssel = höchstens eine offene Bewerbung pro Person und Server
        conn.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                position TEXT NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, user_id)
            )
        """)


def save_application(guild_id: int, user_id: int, position: str, channel_id: int, message_id: int) -> bool:
    """False = die Person hat schon eine offene Bewerbung."""
    with get_connection() as conn:
        return conn.execute(
            "INSERT OR IGNORE INTO applications (guild_id, user_id, position, channel_id, message_id) VALUES (?, ?, ?, ?, ?)",
            (guild_id, user_id, position, channel_id, message_id)
        ).rowcount > 0


def get_application(guild_id: int, user_id: int) -> tuple[str, int, int] | None:
    """(Stelle, channel_id, message_id) der offenen Bewerbung."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT position, channel_id, message_id FROM applications WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ).fetchone()


def close_application(guild_id: int, user_id: int, message_id: int) -> bool:
    """False = schon entschieden. Ein einziger Befehl, damit nicht zwei Admins gleichzeitig entscheiden."""
    with get_connection() as conn:
        return conn.execute(
            "DELETE FROM applications WHERE guild_id = ? AND user_id = ? AND message_id = ?", (guild_id, user_id, message_id)
        ).rowcount > 0
