"""
/setup serveraufbau: legt Rollen und Channels für einen RP-Server an und richtet den Bot gleich mit ein.

Grundregel: Es wird nur ERGÄNZT. Vorhandene Rollen und Channels werden wiederverwendet (über die Bot-Einstellung
oder den Namen), aber nie geändert oder gelöscht. Deshalb kann man den Befehl gefahrlos nochmal ausführen.
"""
import asyncio
import json
from dataclasses import dataclass, field

import discord

from utils.guild_config import get_guild_config
from utils.permissions import RISKY

# ---------- Der Bauplan: hier anpassen, wenn der Server anders aussehen soll ----------

@dataclass
class RolePlan:
    key: str            # Name im Bauplan und (außer "social") Key in guild_settings → roles
    name: str
    color: int

# Von oben nach unten. Keine Rolle bekommt Discord-Rechte: Das Team arbeitet mit den Befehlen vom Bot.
ROLES = [
    RolePlan("co_owner", "Projektleitung", 0xE67E22),
    RolePlan("admin", "Admin", 0xE74C3C),
    RolePlan("moderator", "Moderator", 0x3498DB),
    RolePlan("supporter", "Supporter", 0x2ECC71),
    RolePlan("social", "Social Media Team", 0xE91E63),
    RolePlan("rules_role", "Bürger", 0x95A5A6),
]
LEADS = ["co_owner", "admin"]
MODS = LEADS + ["moderator"]
TEAM = MODS + ["supporter", "social"]

# Wer darf was? (alle anderen sehen den Channel nicht) "see" = sehen, "use" = zusätzlich schreiben/beitreten
ACCESS = {
    "info":     {"see": ["everyone"], "use": LEADS},
    "citizen":  {"see": [], "use": ["rules_role"] + TEAM},
    "news":     {"see": ["rules_role"] + TEAM, "use": LEADS},
    "support":  {"see": ["rules_role"] + TEAM, "use": MODS + ["supporter"]},
    "team":     {"see": [], "use": TEAM},
    "mods":     {"see": [], "use": MODS},
    "leads":    {"see": [], "use": LEADS},
}
PRIVATE = ("team", "mods", "leads")


@dataclass
class ChannelPlan:
    name: str
    access: str
    setting: tuple[str, str] | None = None   # Bot-Einstellung, die auf diesen Channel zeigen soll
    voice: bool = False


@dataclass
class CategoryPlan:
    name: str
    access: str
    channels: list[ChannelPlan] = field(default_factory=list)
    setting: tuple[str, str] | None = None


LAYOUT = [
    CategoryPlan("📌 Info", "info", [
        ChannelPlan("willkommen", "info", ("channels", "welcome_channel")),
        ChannelPlan("regeln", "info", ("channels", "rules_channel")),
        ChannelPlan("ankündigungen", "info"),
    ]),
    CategoryPlan("💬 Community", "citizen", [
        ChannelPlan("chat", "citizen"),
        ChannelPlan("bilder-und-clips", "citizen"),
        ChannelPlan("vorschläge", "citizen"),
        ChannelPlan("Talk 1", "citizen", voice=True),
        ChannelPlan("Talk 2", "citizen", voice=True),
    ]),
    CategoryPlan("🏴 Fraktionen", "news", [
        ChannelPlan("fraktions-news", "news", ("factions", "announce_channel")),
        ChannelPlan("fraktionen", "news", ("factions", "list_channel")),
    ]),
    CategoryPlan("🎫 Hilfe", "news", [
        ChannelPlan("tickets", "news"),
        ChannelPlan("bewerben", "news"),
        ChannelPlan("Support-Warteraum", "citizen", ("support", "waiting_room"), voice=True),
        ChannelPlan("Support 1", "support", voice=True),
        ChannelPlan("Support 2", "support", voice=True),
    ]),
    CategoryPlan("🔒 Team", "team", [
        ChannelPlan("team-chat", "team"),
        ChannelPlan("support-ping", "team", ("support", "ping_channel")),
        ChannelPlan("bewerbungen", "leads", ("applications", "channel")),
        ChannelPlan("mod-log", "mods", ("log_channels", "moderation")),
        ChannelPlan("Team-Talk", "team", voice=True),
    ]),
    CategoryPlan("📂 Tickets offen", "mods", setting=("tickets", "category_open")),
    CategoryPlan("📂 Ticket-Archiv", "mods", setting=("tickets", "category_closed")),
]

POSITIONS = ["Supporter", "Moderator", "Social Media Team"]

RULES = (
    "**1.** Seid freundlich. Keine Beleidigungen, kein Mobbing, keine Diskriminierung.\n"
    "**2.** Kein Spam, keine Werbung und keine Einladungen zu anderen Servern.\n"
    "**3.** Keine Inhalte, die nichts für Kinder und Jugendliche sind.\n"
    "**4.** Gebt keine privaten Daten weiter: keine Adresse, Telefonnummer, Schule oder Passwörter.\n"
    "**5.** Bleibt im RP fair. Streit klärt ihr mit dem Team, nicht im Chat.\n"
    "**6.** Hört auf das Team. Seid ihr nicht einverstanden, öffnet ein Ticket.\n\n"
    "Mit ✅ bestätigst du die Regeln und schaltest den Server frei.\n"
    "Welche Daten der Bot speichert: <https://chaosbot.de/datenschutz>"
)

NEEDED = discord.Permissions(
    view_channel=True, send_messages=True, embed_links=True, attach_files=True, read_message_history=True,
    add_reactions=True, manage_messages=True, manage_channels=True, manage_roles=True, connect=True, move_members=True)

# ---------- Ab hier: die Umsetzung ----------


def missing_permissions(guild: discord.Guild) -> list[str]:
    have = guild.me.guild_permissions
    return [name for name, needed in NEEDED if needed and not getattr(have, name)]


def find_role(guild: discord.Guild, plan: RolePlan) -> discord.Role | None:
    role = guild.get_role(get_guild_config(guild.id).get_id("roles", plan.key))
    return role or discord.utils.find(lambda r: r.name.lower() == plan.name.lower() and not r.managed, guild.roles)


def find_channel(guild: discord.Guild, plan: ChannelPlan | CategoryPlan):
    """Vorhandener Channel: zuerst der in den Bot-Einstellungen, sonst einer mit gleichem Namen."""
    if isinstance(plan, CategoryPlan):
        kind, candidates = discord.CategoryChannel, guild.categories
    elif plan.voice:
        kind, candidates = discord.VoiceChannel, guild.voice_channels
    else:
        kind, candidates = discord.TextChannel, guild.text_channels
    if plan.setting:
        channel = guild.get_channel(get_guild_config(guild.id).get_id(*plan.setting))
        if isinstance(channel, kind):
            return channel
    return discord.utils.find(lambda c: c.name.lower() == plan.name.lower(), candidates)


def preview(guild: discord.Guild) -> discord.Embed | None:
    """Was würde angelegt? None = es fehlt nichts."""
    embed = discord.Embed(
        title="🏗️ Server aufbauen", color=discord.Color.blurple(),
        description="Das lege ich neu an. Vorhandenes benutze ich weiter, geändert oder gelöscht wird nichts.")
    roles = [plan.name for plan in ROLES if not find_role(guild, plan)]
    if roles:
        embed.add_field(name="Rollen", value=", ".join(roles), inline=False)
    for category in LAYOUT:
        new = [("🔊 " if c.voice else "#") + c.name for c in category.channels if not find_channel(guild, c)]
        if new or not find_channel(guild, category):
            embed.add_field(name=category.name, value=", ".join(new) or "(leer, füllt der Bot)", inline=False)
    if not embed.fields:
        return None
    # Vorhandene Rollen bekommen dadurch Rechte beim Bot, das soll man vorher sehen
    cfg = get_guild_config(guild.id)
    linked = [f"{role.mention} → {plan.name}" for plan in ROLES
              if plan.key != "social" and (role := find_role(guild, plan)) and not cfg.get_id("roles", plan.key)]
    if linked:
        embed.add_field(name="⚠️ Gibt es schon und bekommt diese Stufe beim Bot", value="\n".join(linked), inline=False)
    return embed


def overwrites_for(guild: discord.Guild, access: str, roles: dict[str, discord.Role]) -> dict:
    """Rechte für einen Channel. Discord lässt den Bot nur Rechte setzen, die er selbst hat."""
    mine = guild.me.guild_permissions
    write = {name: True for name in ("send_messages", "connect") if getattr(mine, name)}
    # Auch Threads sperren, sonst könnte man in Nur-Lese-Channels darüber schreiben
    read_only = {name: False for name in ("send_messages", "connect", "create_public_threads", "create_private_threads") if getattr(mine, name)}

    rights = {guild.default_role: discord.PermissionOverwrite(view_channel=False)}
    targets = roles | {"everyone": guild.default_role}
    for key in ACCESS[access]["see"]:
        if key in targets:
            rights[targets[key]] = discord.PermissionOverwrite(view_channel=True, **read_only)
    for key in ACCESS[access]["use"]:
        if key in targets:
            rights[targets[key]] = discord.PermissionOverwrite(view_channel=True, **write)
    rights[guild.me] = discord.PermissionOverwrite(view_channel=True, **write)
    return rights


async def build(bot: discord.Client, guild: discord.Guild, save, author: discord.Member) -> list[str]:
    """Baut den Server. save(section, key, value) speichert eine Bot-Einstellung. Rückgabe: Zeilen für die Antwort."""
    cfg = get_guild_config(guild.id)
    reason = f"Serveraufbau durch {author}"
    notes: list[str] = []
    settings: dict[tuple[str, str], int | str] = {}
    created = {"roles": 0, "channels": 0}

    # 1. Rollen
    roles: dict[str, discord.Role] = {}
    for plan in ROLES:
        role = find_role(guild, plan)
        if role is None:
            role = await guild.create_role(
                name=plan.name, color=discord.Color(plan.color), hoist=True, permissions=discord.Permissions.none(), reason=reason)
            created["roles"] += 1
        roles[plan.key] = role
        if plan.key not in ("social", "rules_role") and not cfg.get_id("roles", plan.key):
            settings["roles", plan.key] = role.id

    # 2. Kategorien und Channels
    new: dict[str, discord.TextChannel] = {}      # frisch angelegte Text-Channels, dort kommen die Panels rein
    by_setting: dict[tuple[str, str], discord.abc.GuildChannel] = {}
    for category_plan in LAYOUT:
        category = find_channel(guild, category_plan)
        if category is None:
            category = await guild.create_category(
                category_plan.name, overwrites=overwrites_for(guild, category_plan.access, roles), reason=reason)
            created["channels"] += 1
        if category_plan.setting:
            by_setting[category_plan.setting] = category
        for plan in category_plan.channels:
            channel = find_channel(guild, plan)
            if channel is None:
                create = guild.create_voice_channel if plan.voice else guild.create_text_channel
                channel = await create(
                    plan.name, category=category, overwrites=overwrites_for(guild, plan.access, roles), reason=reason)
                created["channels"] += 1
                if not plan.voice:
                    new[plan.name] = channel
            elif plan.setting and not cfg.get_id(*plan.setting):
                # Gab es schon und würde jetzt mit dem Bot verknüpft → vorher prüfen, ob das sicher ist
                if plan.access in PRIVATE and channel.permissions_for(guild.default_role).view_channel:
                    notes.append(f"⚠️ {channel.mention} kann jeder sehen, deshalb habe ich ihn nicht verknüpft.")
                    continue
                if not channel.permissions_for(guild.me).view_channel:
                    notes.append(f"⚠️ {channel.mention} kann ich nicht sehen, deshalb habe ich ihn nicht verknüpft.")
                    continue
            if plan.setting:
                by_setting[plan.setting] = channel

    # 3. Bot einrichten, aber nichts überschreiben, was schon eingestellt ist
    for (section, key), channel in by_setting.items():
        current = guild.get_channel(cfg.get_id(section, key))
        if current is None and (section, key) != ("channels", "rules_channel"):  # Regeln: siehe unten
            settings[section, key] = channel.id
    if ("applications", "channel") in settings and not cfg.applications.get("positions"):
        settings["applications", "positions"] = json.dumps(POSITIONS, ensure_ascii=False)

    # 4. Regeln mit ✅ → Bürger
    citizen, rules = roles["rules_role"], new.get("regeln")
    if rules and not cfg.get_id("rules", "message_id"):
        if citizen >= guild.me.top_role or citizen.permissions.value & RISKY.value:
            notes.append(f"⚠️ {citizen.mention} kann ich nicht automatisch vergeben. Bitte `/setup regeln` benutzen.")
        else:
            message = await rules.send(embed=discord.Embed(title="📜 Regeln", description=RULES, color=discord.Color.blurple()))
            await message.add_reaction("✅")
            settings |= {("channels", "rules_channel"): rules.id, ("rules", "message_id"): message.id,
                         ("rules", "reaction_role"): "rules_role", ("roles", "rules_role"): citizen.id}

    elif rules is None and not cfg.get_id("rules", "message_id"):
        notes.append("ℹ️ „regeln“ gab es schon. Die Regel-Bestätigung richtest du mit `/setup regeln` ein.")

    for (section, key), value in settings.items():
        save(section, key, value)

    # 5. Panels und Fraktionsliste. Discord meldet neue Channels einen Moment später, deshalb kurz warten
    await asyncio.sleep(2)
    for name, cog_name in (("tickets", "Tickets"), ("bewerben", "Applications")):
        cog = bot.get_cog(cog_name)
        if cog and name in new:
            await cog.send_panel(new[name])
        elif cog:
            command = "/send_ticket_panel" if name == "tickets" else "/bewerbung panel"
            notes.append(f"ℹ️ „{name}“ gab es schon. Falls dort noch kein Panel steht: `{command}`")
    if (cog := bot.get_cog("Factions")) and ("factions", "list_channel") in settings:
        if warning := (await cog.refresh_list(guild)).strip():
            notes.append(warning)

    return [f"✅ Fertig! {created['roles']} Rollen und {created['channels']} Channels angelegt.", *notes]
