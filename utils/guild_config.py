from utils.config import config
from utils import guild_settings_db as db


GUILD_SELECTIONS = ("roles", "channels", "log_channels", "rules", "tickets", "twitch", "birthday")
# Dazu kommt Section "automod" (Keys "enabled": Schalter für fremde Server, "invites": fremde Einladungen löschen), siehe /setup automod
# und Section "support" (Keys "waiting_room", "ping_channel"), siehe /setup support,
# und Section "factions" (Keys "announce_channel", "ping_role", "list_channel", "list_message"), siehe /setup fraktionen,
# und Section "applications" (Keys "channel", "ping_role", "positions" als JSON-Liste), siehe /setup bewerbungen,
# und Section "modules" (Modulname → "1"/"0"), siehe utils/modules.py

class GuildConfig:
    def __init__(self, guild_id: int, data:dict):
        self.guild_id = guild_id
        self._data = data


    def _section(self, name: str) -> dict:
        return self._data.get(name, {})

    def get_text(self, section: str, key: str) -> str:
        return self._section(section).get(key) or ""

    def get_id(self, section: str, key: str) -> int:
        """Channel-/Rollen-ID als Zahl. 0 = nicht eingerichtet."""
        try:
            return int(self._section(section).get(key) or 0)
        except (TypeError, ValueError):
            return 0

    @property
    def roles(self) -> dict:
        return self._section("roles")

    @property
    def channels(self) -> dict:
        return self._section("channels")

    @property
    def log_channels(self) -> dict:
        return self._section("log_channels")

    @property
    def rules(self) -> dict:
        return self._section("rules")

    @property
    def tickets(self) -> dict:
        return self._section("tickets")

    @property
    def twitch(self) -> dict:
        return self._section("twitch")

    @property
    def birthday(self) -> dict:
        return self._section("birthday")

    @property
    def modules(self) -> dict:
        return self._section("modules")

    @property
    def applications(self) -> dict:
        return self._section("applications")

    @property
    def automod_enabled(self) -> bool:
        """Hauptserver: Schalter aus config.yaml. Fremde Server: erst nach /setup automod."""
        if not config.automod.get("enabled", False):
            return False
        if self.guild_id == config.guild_id:
            return True
        return self._section("automod").get("enabled") == "1"

    @property
    def automod_invites(self) -> bool:
        """Fremde Einladungen löschen? Auf jedem Server (auch dem Hauptserver) erst nach dem Einschalten."""
        return self._section("automod").get("invites") == "1"

        #-GLOBAL CONFIGS
    @property
    def permissions(self) -> dict:
        return config.permissions

    @property
    def automod(self) -> dict:
        return config.automod

    @property
    def moderation(self) -> dict:
        return config.moderation

    @property
    def features(self) -> dict:
        return config.features

_cache: dict[int, GuildConfig] = {}


def get_guild_config(guild_id: int) -> GuildConfig:
    if guild_id not in _cache:
        _cache[guild_id] = _load(guild_id)
    return _cache[guild_id]


def _load(guild_id: int) -> GuildConfig:
    data = {}
    for section, key, value in db.get_settings(guild_id):
        data.setdefault(section, {})[key] = value
    return GuildConfig(guild_id, data)

def get_log_channel_id(guild_id: int, key: str) -> int:
    """Log-Channel ("moderation" oder "bot") des jeweiligen Servers. 0 = keiner."""
    return get_guild_config(guild_id).get_id("log_channels", key)

def clear_cache(guild_id: int):
    _cache.pop(guild_id, None)

def update_setting(guild_id: int, section: str, key: str, value):
    db.set_setting(guild_id, section, key, value)
    _cache.pop(guild_id, None)

def seed_from_config(guild_id: int) -> bool:
    """Kopiert einmalig die Werte aus der config.yaml in die DB."""
    if db.has_setting(guild_id):
        return False

    for section in GUILD_SELECTIONS:
        values = getattr(config, section) or {}
        for key, value in values.items():
            if isinstance(value, (dict, list, bool)):
                continue
            db.set_setting(guild_id, section, key, value)

    _cache.pop(guild_id, None)    
    return True
