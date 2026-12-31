import discord
from enum import IntEnum
from utils.config import config
from utils.guild_config import get_guild_config

class PermLevel(IntEnum):
    MEMBER = 0
    SUPPORT = 5
    MOD = 10
    ADMIN = 20
    DEV = 30
    CO_OWNER = 35
    OWNER = 40

# Rollen mit solchen Rechten vergibt der Bot nie automatisch (Fraktionen, Bürger-Rolle), sonst bekäme jemand versehentlich Mod-Rechte
RISKY = discord.Permissions.elevated() | discord.Permissions(
    moderate_members=True, manage_nicknames=True, manage_events=True, mention_everyone=True,
    mute_members=True, deafen_members=True, move_members=True, view_audit_log=True)

# Rollen-Key (wie in config.yaml / guild_settings) → Level
ROLE_KEY_TO_LEVEL = {
    "member_1": PermLevel.MEMBER,
    "member_2": PermLevel.MEMBER,
    "member_3": PermLevel.MEMBER,
    "member_4": PermLevel.MEMBER,
    "supporter": PermLevel.SUPPORT,
    "moderator": PermLevel.MOD,
    "admin": PermLevel.ADMIN,
    "dev": PermLevel.DEV,
    "co_owner": PermLevel.CO_OWNER,
    "owner": PermLevel.OWNER,
}

def get_role_to_level(guild_id: int) -> dict[int, PermLevel]:
    """Rollen-ID → Level, mit den Rollen DIESES Servers."""
    guild_cfg = get_guild_config(guild_id)
    mapping = {}
    for key, level in ROLE_KEY_TO_LEVEL.items():
        role_id = guild_cfg.get_id("roles", key)
        if role_id:
            mapping[role_id] = max(level, mapping.get(role_id, level))
    return mapping


def get_user_perm_level(member: discord.Member) -> PermLevel:
    # Safety-Fallback: Discord-Admin = Owner-Level
    security_cfg = config.security 
    if (member.guild_permissions.administrator and
        security_cfg.get("admin_is_owner", False)
        and not security_cfg.get("owner_role_only", False)
        ):    
        return PermLevel.OWNER
    
    highest = PermLevel.MEMBER

    # Fremde Server haben am Anfang keine Rollen eingerichtet. Damit dort trotzdem
    # jemand Rechte hat: Server-Inhaber = OWNER, Discord-Admins = ADMIN.
    # Auf dem Hauptserver zählen weiterhin nur die Rollen.
    if member.guild.id != config.guild_id:
        if member.id == member.guild.owner_id:
            return PermLevel.OWNER
        if member.guild_permissions.administrator:
            highest = PermLevel.ADMIN

    role_to_level = get_role_to_level(member.guild.id)
    for role in member.roles:
        level = role_to_level.get(role.id)
        if level and level > highest:
            highest = level

    return highest

def get_required_perm_level(action: str) -> PermLevel:
    perm_cfg = config.permissions.get(action)
    if not perm_cfg:
        return PermLevel.DEV 

    return PermLevel(perm_cfg.get("min_level", PermLevel.DEV))

def has_permission(member: discord.Member, action: str) -> bool:
    return get_user_perm_level(member) >= get_required_perm_level(action)
