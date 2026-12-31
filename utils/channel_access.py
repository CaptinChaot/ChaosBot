"""
/setup rechte: stellt ein, wer eine vorhandene Kategorie (oder einen Channel) sehen und benutzen darf.

Benutzt dieselben Stufen wie der Serveraufbau (ACCESS). Geändert werden nur "ansehen", "schreiben", "beitreten"
und Threads, und nur für @everyone, Mitglieder, Team und Bot. Alles andere bleibt, wie es war.
"""
from dataclasses import dataclass, field

import discord

from utils import faction_db
from utils.guild_config import get_guild_config
from utils.server_layout import ACCESS, TEMPLATES

LEVELS = {
    "info": "Alle sehen es, nur die Leitung schreibt",
    "news": "Mitglieder lesen, nur die Leitung schreibt",
    "member": "Mitglieder sehen und schreiben",
    "team": "Nur das Team",
    "mods": "Nur Moderatoren, Admins und Leitung",
    "leads": "Nur Admins und Leitung",
}
TEAM_KEYS = ("owner", "co_owner", "admin", "moderator", "supporter")
FIELDS = ("view_channel", "send_messages", "connect", "create_public_threads", "create_private_threads")

# Channels, in denen der Bot Vertrauliches postet → nur in diesen Stufen erlaubt
PROTECTED = {("applications", "channel"): ("leads",), ("log_channels", "moderation"): ("mods", "leads")}


def member_role(guild: discord.Guild) -> discord.Role | None:
    """Rolle normaler Mitglieder: die von der Regel-Bestätigung, sonst eine mit üblichem Namen."""
    cfg = get_guild_config(guild.id)
    role = guild.get_role(cfg.get_id("roles", "rules_role")) or guild.get_role(cfg.get_id("roles", cfg.rules.get("reaction_role") or ""))
    names = {plan.name.lower() for template in TEMPLATES.values() for plan in template.roles if plan.key == "rules_role"}
    return role or discord.utils.find(lambda r: r.name.lower() in names, guild.roles)


def known_roles(guild: discord.Guild) -> dict[str, discord.Role]:
    cfg = get_guild_config(guild.id)
    roles = {key: guild.get_role(cfg.get_id("roles", key)) for key in TEAM_KEYS}
    roles["social"] = discord.utils.find(lambda r: r.name.lower() == "social media team", guild.roles)
    roles["rules_role"] = member_role(guild)
    return {key: role for key, role in roles.items() if role}


def blocked_reason(channel: discord.abc.GuildChannel) -> str | None:
    """Tickets und Fraktionen verwaltet der Bot selbst, da würde man sich nur etwas zerschießen."""
    guild, cfg = channel.guild, get_guild_config(channel.guild.id)
    category_id = channel.id if isinstance(channel, discord.CategoryChannel) else channel.category_id
    if category_id and category_id in (cfg.get_id("tickets", "category_open"), cfg.get_id("tickets", "category_closed")):
        return "Die Rechte in den Ticket-Kategorien verwaltet der Bot selbst."
    if category_id and category_id in {f.category_id for f in faction_db.get_factions(guild.id)}:
        return "Die Rechte der Fraktions-Kanäle verwaltet der Bot selbst (`/fraktion aufnehmen` und `entlassen`)."
    return None


def new_overwrites(channel: discord.abc.GuildChannel, level: str, roles: dict[str, discord.Role], extra: discord.Role | None) -> dict:
    guild = channel.guild
    mine = guild.me.guild_permissions
    see = {roles[key] for key in ACCESS[level]["see"] if key in roles}
    use = {roles[key] for key in ACCESS[level]["use"] if key in roles} | {guild.me}
    if extra:
        use.add(extra)
    if "everyone" in ACCESS[level]["see"]:
        see.add(guild.default_role)

    result = dict(channel.overwrites)
    for target in {*roles.values(), guild.default_role} | see | use:
        overwrite = result.get(target) or discord.PermissionOverwrite()
        values = dict.fromkeys(FIELDS)                       # None = keine eigene Regel
        if target in use:
            values |= {"view_channel": True, "send_messages": True, "connect": True}
        elif target in see:
            values = dict.fromkeys(FIELDS, False) | {"view_channel": True}
        elif target == guild.default_role:
            values["view_channel"] = False
        # Discord lässt den Bot nur Rechte setzen, die er selbst hat
        overwrite.update(**{name: value for name, value in values.items() if value is None or getattr(mine, name)})
        if overwrite.is_empty():
            result.pop(target, None)
        else:
            result[target] = overwrite
    return result


def suggestions(guild: discord.Guild, current: str) -> list[tuple[str, str]]:
    """(Anzeige, ID) für die Auswahl: Kategorien zuerst, dann Channels. Was der Bot selbst verwaltet, fehlt."""
    result = []
    for category in guild.categories:
        result.append((category, f"📁 {category.name} ({len(category.channels)} Channels)"))
    for channel in [*guild.text_channels, *guild.voice_channels]:
        icon = "🔊 " if isinstance(channel, discord.VoiceChannel) else "#"
        result.append((channel, f"{icon}{channel.name}" + (f" · in {channel.category.name}" if channel.category else "")))
    return [(label[:100], str(channel.id)) for channel, label in result
            if current.lower() in label.lower() and not blocked_reason(channel)][:25]


def find_channel(guild: discord.Guild, value: str) -> discord.abc.GuildChannel | None:
    """value ist die ID aus der Auswahl oder ein von Hand getippter Name (Kategorien gehen vor)."""
    channels = [*guild.categories, *guild.text_channels, *guild.voice_channels]
    name = value.strip().lstrip("#").lower()
    return (next((c for c in channels if str(c.id) == value), None)
            or next((c for c in channels if c.name.lower() == name), None))


@dataclass
class Plan:
    level: str
    roles: dict[str, discord.Role]
    extra: discord.Role | None
    change: list = field(default_factory=list)      # wird immer geändert
    own: list = field(default_factory=list)         # hat eigene Rechte → nur auf Wunsch
    protected: list = field(default_factory=list)   # vertraulich → nie
    denied: list = field(default_factory=list)      # Bot darf nicht


def make_plan(where: discord.abc.GuildChannel, level: str, roles: dict[str, discord.Role], extra: discord.Role | None) -> Plan:
    cfg, plan = get_guild_config(where.guild.id), Plan(level, roles, extra)
    protected = {cfg.get_id(*setting) for setting, levels in PROTECTED.items() if level not in levels}
    children = where.channels if isinstance(where, discord.CategoryChannel) else []
    for channel in [where, *children]:
        perms = channel.permissions_for(where.guild.me)
        if channel.id in protected:
            plan.protected.append(channel)
        elif not (perms.view_channel and perms.manage_channels and perms.manage_roles):
            plan.denied.append(channel)
        elif channel is not where and not channel.permissions_synced:
            plan.own.append(channel)
        else:
            plan.change.append(channel)
    return plan


def describe(plan: Plan, where: discord.abc.GuildChannel) -> discord.Embed:
    guild = where.guild
    names = lambda channels: ", ".join(c.mention if not isinstance(c, discord.CategoryChannel) else f"**{c.name}**" for c in channels)[:1000]
    rights = new_overwrites(where, plan.level, plan.roles, plan.extra)
    mentions = lambda send: ", ".join(
        "@everyone" if t == guild.default_role else getattr(t, "mention", "gelöschte Rolle") for t, o in rights.items()
        if o.view_channel and (o.send_messages is not False) == send and t != guild.me)[:1000] or "—"

    embed = discord.Embed(title=f"🔐 {LEVELS[plan.level]}", color=discord.Color.blurple())
    embed.add_field(name="Sehen und benutzen", value=mentions(True), inline=False)
    embed.add_field(name="Nur ansehen", value=mentions(False), inline=False)
    embed.add_field(name="Wird geändert", value=names(plan.change) or "—", inline=False)
    if plan.own:
        embed.add_field(name="Hat eigene Rechte (bleibt, außer du nimmst den roten Knopf)", value=names(plan.own), inline=False)
    if plan.protected:
        embed.add_field(name="Bleibt geschützt, hier postet der Bot Vertrauliches", value=names(plan.protected), inline=False)
    if plan.denied:
        embed.add_field(name="⚠️ Darf ich nicht ändern", inline=False, value=names(plan.denied) +
                        "\nGib mir dort „Kanal ansehen“ und „Kanäle verwalten“.")
    # Mit Administrator sieht man immer alles, egal was hier eingestellt ist
    leaky = [r for r in (guild.default_role, plan.roles.get("rules_role")) if r and r.permissions.administrator]
    if leaky:
        embed.add_field(name="🚨 Achtung", inline=False, value=", ".join(r.mention for r in leaky) +
                        " hat das Recht **Administrator** und sieht deshalb trotzdem ALLES. Nimm es in den Servereinstellungen unter Rollen raus.")
    return embed


async def apply(plan: Plan, *, include_own: bool, reason: str) -> tuple[dict, list]:
    """Rückgabe: (alte Rechte pro Channel zum Rückgängigmachen, Channels mit Fehler)."""
    old, failed = {}, []
    for channel in plan.change + (plan.own if include_own else []):
        before = dict(channel.overwrites)
        try:
            await channel.edit(overwrites=new_overwrites(channel, plan.level, plan.roles, plan.extra), reason=reason)
            old[channel] = before
        except discord.HTTPException:
            failed.append(channel)
    return old, failed


async def restore(old: dict, reason: str) -> list:
    failed = []
    for channel, overwrites in old.items():
        try:
            await channel.edit(overwrites=overwrites, reason=reason)
        except discord.HTTPException:
            failed.append(channel)
    return failed
