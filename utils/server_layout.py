"""
/setup serveraufbau: legt je nach Server-Art (RP, Gaming, Community) Rollen und Channels an und richtet den Bot gleich mit ein.

Grundregel: Es wird nur ERGÄNZT. Vorhandene Rollen und Channels werden wiederverwendet (über die Bot-Einstellung
oder den Namen), aber nie geändert oder gelöscht. Deshalb kann man den Befehl gefahrlos nochmal ausführen.
"""
import asyncio
import json
from dataclasses import dataclass, field

import discord

from utils.guild_config import get_guild_config
from utils.permissions import RISKY

# ---------- Die Baupläne: hier anpassen, wenn ein Server anders aussehen soll (ganz unten steht TEMPLATES) ----------

@dataclass
class RolePlan:
    key: str            # Name im Bauplan und (außer "social") Key in guild_settings → roles
    name: str
    color: int

# Keine Rolle bekommt Discord-Rechte: Das Team arbeitet mit den Befehlen vom Bot.
def make_roles(lead: str, member: str, *, social: bool) -> list[RolePlan]:
    """Von oben nach unten. Die Keys sind bei jeder Server-Art gleich, nur die Namen unterscheiden sich."""
    roles = [
        RolePlan("co_owner", lead, 0xE67E22),
        RolePlan("admin", "Admin", 0xE74C3C),
        RolePlan("moderator", "Moderator", 0x3498DB),
        RolePlan("supporter", "Supporter", 0x2ECC71),
    ]
    if social:
        roles.append(RolePlan("social", "Social Media Team", 0xE91E63))
    return [*roles, RolePlan("rules_role", member, 0x95A5A6)]

LEADS = ["owner", "co_owner", "admin"]  # "owner" legt der Aufbau nicht an, zählt aber, wenn es ihn gibt
MODS = LEADS + ["moderator"]
TEAM = MODS + ["supporter", "social"]

# Wer darf was? (alle anderen sehen den Channel nicht) "see" = sehen, "use" = zusätzlich schreiben/beitreten
ACCESS = {
    "info":     {"see": ["everyone"], "use": LEADS},
    "member":  {"see": [], "use": ["rules_role"] + TEAM},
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


# Bausteine, die jeder Server bekommt
INFO = CategoryPlan("📌 Info", "info", [
    ChannelPlan("willkommen", "info", ("channels", "welcome_channel")),
    ChannelPlan("regeln", "info", ("channels", "rules_channel")),
    ChannelPlan("ankündigungen", "info"),
])
HELP = CategoryPlan("🎫 Hilfe", "news", [
    ChannelPlan("tickets", "news"),
    ChannelPlan("bewerben", "news"),
    ChannelPlan("Support-Warteraum", "member", ("support", "waiting_room"), voice=True),
    ChannelPlan("Support 1", "support", voice=True),
    ChannelPlan("Support 2", "support", voice=True),
])
STAFF = [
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


def community(*extra: ChannelPlan) -> CategoryPlan:
    return CategoryPlan("💬 Community", "member", [
        ChannelPlan("chat", "member"),
        ChannelPlan("bilder-und-clips", "member"),
        ChannelPlan("vorschläge", "member"),
        *extra,
        ChannelPlan("Talk 1", "member", voice=True),
        ChannelPlan("Talk 2", "member", voice=True),
    ])


def make_rules(special: str) -> str:
    return (
        "**1.** Seid freundlich. Keine Beleidigungen, kein Mobbing, keine Diskriminierung.\n"
        "**2.** Kein Spam, keine Werbung und keine Einladungen zu anderen Servern.\n"
        "**3.** Keine Inhalte, die nichts für Kinder und Jugendliche sind.\n"
        "**4.** Gebt keine privaten Daten weiter: keine Adresse, Telefonnummer, Schule oder Passwörter.\n"
        f"**5.** {special}\n"
        "**6.** Hört auf das Team. Seid ihr nicht einverstanden, öffnet ein Ticket.\n\n"
        "Mit ✅ bestätigst du die Regeln und schaltest den Server frei.\n"
        "Welche Daten der Bot speichert: <https://chaosbot.de/datenschutz>"
    )


@dataclass
class Template:
    label: str                  # so steht es in der Auswahl
    roles: list[RolePlan]
    layout: list[CategoryPlan]
    positions: list[str]        # darauf kann man sich bewerben
    rules: str
    hint: str = ""              # Tipp nach dem Aufbau


TEMPLATES = {
    "rp": Template(
        "RP-Server (mit Fraktionen)", make_roles("Projektleitung", "Bürger", social=True),
        [INFO, community(), CategoryPlan("🏴 Fraktionen", "news", [
            ChannelPlan("fraktions-news", "news", ("factions", "announce_channel")),
            ChannelPlan("fraktionen", "news", ("factions", "list_channel")),
        ]), HELP, *STAFF],
        ["Supporter", "Moderator", "Social Media Team"],
        make_rules("Bleibt im RP fair. Streit klärt ihr mit dem Team, nicht im Chat."),
        "Fraktionen anlegen: `/fraktion erstellen`"),
    "gaming": Template(
        "Gaming-Server (Mitspieler, Streams, Giveaways)", make_roles("Server-Leitung", "Mitglied", social=True),
        [INFO, community(), CategoryPlan("🎮 Gaming", "member", [
            ChannelPlan("mitspieler-suche", "member"),
            ChannelPlan("spiele-chat", "member"),
            ChannelPlan("streams", "news"),
            ChannelPlan("giveaways", "news"),
            ChannelPlan("Zocken 1", "member", voice=True),
            ChannelPlan("Zocken 2", "member", voice=True),
            ChannelPlan("Zocken 3", "member", voice=True),
        ]), HELP, *STAFF],
        ["Supporter", "Moderator", "Social Media Team"],
        make_rules("Kein Cheaten und kein Verkauf von Accounts. Verlieren gehört dazu, bleibt trotzdem fair."),
        "Streams ankündigen: `/setup twitch` mit #streams · Giveaway: `/giveaway_start` in #giveaways"),
    "community": Template(
        "Community-Server (ganz normal)", make_roles("Server-Leitung", "Mitglied", social=False),
        [INFO, community(ChannelPlan("off-topic", "member"), ChannelPlan("events", "news")), HELP, *STAFF],
        ["Supporter", "Moderator"],
        make_rules("Bleibt beim Thema des Channels. Für alles andere gibt es #off-topic.")),
}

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


def preview(guild: discord.Guild, template: Template) -> discord.Embed | None:
    """Was würde angelegt? None = es fehlt nichts."""
    embed = discord.Embed(
        title=f"🏗️ {template.label}", color=discord.Color.blurple(),
        description="Das lege ich neu an. Vorhandenes benutze ich weiter, geändert oder gelöscht wird nichts.")
    roles = [plan.name for plan in template.roles if not find_role(guild, plan)]
    if roles:
        embed.add_field(name="Rollen", value=", ".join(roles), inline=False)
    for category in template.layout:
        new = [("🔊 " if c.voice else "#") + c.name for c in category.channels if not find_channel(guild, c)]
        if new or not find_channel(guild, category):
            embed.add_field(name=category.name, value=", ".join(new) or "(leer, füllt der Bot)", inline=False)
    if not embed.fields:
        return None
    # Vorhandene Rollen bekommen dadurch Rechte beim Bot, das soll man vorher sehen
    cfg = get_guild_config(guild.id)
    linked = [f"{role.mention} → {plan.name}" for plan in template.roles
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


async def build(bot: discord.Client, guild: discord.Guild, template: Template, save, author: discord.Member) -> list[str]:
    """Baut den Server. save(section, key, value) speichert eine Bot-Einstellung. Rückgabe: Zeilen für die Antwort."""
    cfg = get_guild_config(guild.id)
    reason = f"Serveraufbau durch {author}"
    notes: list[str] = []
    settings: dict[tuple[str, str], int | str] = {}
    created = {"roles": 0, "channels": 0}

    # 1. Rollen
    roles: dict[str, discord.Role] = {}
    for plan in template.roles:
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
    for category_plan in template.layout:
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
        settings["applications", "positions"] = json.dumps(template.positions, ensure_ascii=False)

    # 4. Regeln mit ✅ → Bürger bzw. Mitglied
    member_role, rules = roles["rules_role"], new.get("regeln")
    if rules and not cfg.get_id("rules", "message_id"):
        if member_role >= guild.me.top_role or member_role.permissions.value & RISKY.value:
            notes.append(f"⚠️ {member_role.mention} kann ich nicht automatisch vergeben. Bitte `/setup regeln` benutzen.")
        else:
            message = await rules.send(embed=discord.Embed(title="📜 Regeln", description=template.rules, color=discord.Color.blurple()))
            await message.add_reaction("✅")
            settings |= {("channels", "rules_channel"): rules.id, ("rules", "message_id"): message.id,
                         ("rules", "reaction_role"): "rules_role", ("roles", "rules_role"): member_role.id}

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

    return [f"✅ Fertig! {created['roles']} Rollen und {created['channels']} Channels angelegt.", *notes, *([f"💡 {template.hint}"] if template.hint else [])]
