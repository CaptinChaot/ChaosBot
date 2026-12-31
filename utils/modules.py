"""
Module: Funktionen, die jeder Server für sich an- und ausschalten kann (/setup modul).

Discord kann globale Befehle nicht auf einzelnen Servern verstecken. Deshalb werden die Befehle der Module gar
nicht global registriert, sondern nur auf den Servern, auf denen das Modul an ist.
"""
import hashlib
import json
from dataclasses import dataclass

import discord
from discord.ext import commands

from utils import faction_db
from utils.guild_config import get_guild_config, update_setting
from utils.logger import logger, guild_log


@dataclass
class Module:
    label: str
    commands: tuple[str, ...]   # Namen der Slash-Commands (bei Gruppen nur der erste Teil)
    default: bool = True        # Zustand, solange auf dem Server nichts eingestellt ist


MODULES = {
    "fraktionen": Module("Fraktionen (RP)", ("fraktion",), default=False),
    "bewerbungen": Module("Bewerbungen", ("bewerbung",)),
    "giveaways": Module("Giveaways", ("giveaway_start", "giveaway_end")),
    "geburtstage": Module("Geburtstage", ("birthday", "set_birthday")),
}


def is_enabled(guild_id: int, key: str) -> bool:
    cfg = get_guild_config(guild_id)
    value = cfg.modules.get(key)
    if value is not None:
        return value == "1"
    if key == "fraktionen":  # Server, die Fraktionen schon vor den Modulen benutzt haben
        return bool(cfg.get_id("factions", "announce_channel") or faction_db.get_factions(guild_id))
    return MODULES[key].default


def collect(bot: commands.Bot):
    """Nimmt die Befehle der Module aus der globalen Liste und merkt sie sich. Nach jedem Laden von Cogs nötig."""
    store = bot.__dict__.setdefault("module_commands", {})
    for module in MODULES.values():
        for name in module.commands:
            if command := bot.tree.remove_command(name):
                store[name] = command


def apply(bot: commands.Bot, guild_id: int):
    """Trägt im Bot ein, welche Modul-Befehle es auf diesem Server gibt (noch ohne Discord Bescheid zu sagen)."""
    guild = discord.Object(id=guild_id)
    bot.tree.clear_commands(guild=guild)
    for key, module in MODULES.items():
        if is_enabled(guild_id, key):
            for name in module.commands:
                if name in bot.module_commands:
                    bot.tree.add_command(bot.module_commands[name], guild=guild)


def reapply(bot: commands.Bot):
    """Nach /reload: Die neu geladenen Befehle wieder den richtigen Servern zuordnen."""
    collect(bot)
    for guild in bot.guilds:
        apply(bot, guild.id)


async def sync(bot: commands.Bot, guild_id: int, *, force: bool = False) -> bool:
    """Meldet die Befehle dieses Servers an Discord, aber nur, wenn sich etwas geändert hat."""
    apply(bot, guild_id)
    guild = discord.Object(id=guild_id)
    payload = [command.to_dict(bot.tree) for command in bot.tree.get_commands(guild=guild)]
    signature = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]
    if not force and get_guild_config(guild_id).modules.get("_synced") == signature:
        return True
    try:
        await bot.tree.sync(guild=guild)
    except discord.HTTPException as e:
        guild_log(guild_id).warning(f"[Module] Befehle konnten nicht angemeldet werden: {e}")
        return False
    update_setting(guild_id, "modules", "_synced", signature)
    return True


async def sync_all(bot: commands.Bot):
    for guild in bot.guilds:
        await sync(bot, guild.id)
    logger.info(f"[Module] Befehle für {len(bot.guilds)} Server geprüft")


async def set_enabled(bot: commands.Bot, guild_id: int, key: str, on: bool) -> bool:
    update_setting(guild_id, "modules", key, "1" if on else "0")
    return await sync(bot, guild_id)
