import sqlite3
from dataclasses import dataclass
from pathlib import Path

DB_PATH = Path("data/factions.db")
COLUMNS = "id, guild_id, name, description, leader_id, role_id, category_id"


@dataclass
class Faction:
    id: int
    guild_id: int
    name: str
    description: str
    leader_id: int
    role_id: int | None
    category_id: int | None = None  # Kategorie mit den eigenen Kanälen


def get_connection():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(DB_PATH)


def init_faction_db():
    with get_connection() as conn:
        # NOCASE: "Polizei" und "polizei" sind dieselbe Fraktion
        conn.execute("""
            CREATE TABLE IF NOT EXISTS factions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                name TEXT NOT NULL COLLATE NOCASE,
                description TEXT NOT NULL,
                leader_id INTEGER NOT NULL,
                role_id INTEGER,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (guild_id, name)
            )
        """)
        # Spalte kam später dazu → bei bestehenden Datenbanken nachrüsten
        if "category_id" not in {row[1] for row in conn.execute("PRAGMA table_info(factions)")}:
            conn.execute("ALTER TABLE factions ADD COLUMN category_id INTEGER")


def add_faction(guild_id: int, name: str, description: str, leader_id: int, role_id: int | None) -> Faction | None:
    """None = Name ist auf diesem Server schon vergeben."""
    try:
        with get_connection() as conn:
            cursor = conn.execute(
                "INSERT INTO factions (guild_id, name, description, leader_id, role_id) VALUES (?, ?, ?, ?, ?)",
                (guild_id, name, description, leader_id, role_id)
            )
            return Faction(cursor.lastrowid, guild_id, name, description, leader_id, role_id)
    except sqlite3.IntegrityError:
        return None


def get_factions(guild_id: int) -> list[Faction]:
    with get_connection() as conn:
        return [Faction(*row) for row in conn.execute(
            f"SELECT {COLUMNS} FROM factions WHERE guild_id = ? ORDER BY name", (guild_id,)
        )]


def update_faction(faction: Faction) -> bool:
    """False = Name ist schon vergeben."""
    try:
        with get_connection() as conn:
            conn.execute(
                "UPDATE factions SET name = ?, description = ?, leader_id = ?, role_id = ?, category_id = ? WHERE id = ? AND guild_id = ?",
                (faction.name, faction.description, faction.leader_id, faction.role_id, faction.category_id,
                 faction.id, faction.guild_id)
            )
            return True
    except sqlite3.IntegrityError:
        return False


def delete_faction(guild_id: int, faction_id: int) -> bool:
    """False = gab es nicht mehr (z.B. zwei Admins gleichzeitig)."""
    with get_connection() as conn:
        return conn.execute("DELETE FROM factions WHERE id = ? AND guild_id = ?", (faction_id, guild_id)).rowcount > 0
