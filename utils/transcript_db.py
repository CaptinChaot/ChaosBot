"""Ticket-Daten: fortlaufende Nummern und wo Verläufe gepostet wurden (für das Löschen nach Ablauf der Frist)."""
import sqlite3
from pathlib import Path

DB_PATH = Path("data/transcripts.db")

def get_connection():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(DB_PATH)

def init_transcript_db():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS transcripts (
                message_id INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL,
                guild_id INTEGER NOT NULL,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

def init_ticket_numbers():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ticket_numbers (
                guild_id INTEGER PRIMARY KEY,
                last_number INTEGER NOT NULL
            )
        """)

def next_ticket_number(guild_id: int) -> int:
    """Zählt pro Server hoch. Ein einziger Befehl, damit zwei gleichzeitige Tickets nie dieselbe Nummer bekommen."""
    with get_connection() as conn:
        return conn.execute(
            "INSERT INTO ticket_numbers (guild_id, last_number) VALUES (?, 1) "
            "ON CONFLICT(guild_id) DO UPDATE SET last_number = last_number + 1 RETURNING last_number",
            (guild_id,)
        ).fetchall()[0][0]

def save_transcript_message(guild_id: int, channel_id: int, message_id: int):
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO transcripts (message_id, channel_id, guild_id) VALUES (?, ?, ?)",
            (message_id, channel_id, guild_id)
        )

def get_old_transcripts(guild_id: int, days: int) -> list[tuple[int, int]]:
    """(channel_id, message_id) aller Verläufe, die älter als X Tage sind."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT channel_id, message_id FROM transcripts "
            "WHERE guild_id = ? AND datetime(created_at) < datetime('now', ?)",
            (guild_id, f"-{days} days")
        ).fetchall()

def delete_transcript_entry(message_id: int):
    with get_connection() as conn:
        conn.execute("DELETE FROM transcripts WHERE message_id = ?", (message_id,))
