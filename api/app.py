import os
import asyncio
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode
import httpx
import discord
from fastapi import FastAPI, Request, Depends, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse, FileResponse
from starlette.middleware.sessions import SessionMiddleware

from utils import modules, settings_schema
from utils.auth import role_at_least
from utils.config import config
from utils.guild_config import get_guild_config, get_log_channel_id
from utils.logger import logger, log_to_channel, guild_log, parse_log_line, LOG_FILE
from utils.server_layout import NEEDED, PRIVATE, TEMPLATES
from utils.permissions import get_user_perm_level, has_permission, PermLevel

# KEIN load_dotenv() mehr hier: main.py lädt schon die richtige Datei (.env ODER .env.dev).
# Vorher hat diese Datei zusätzlich immer die Prod-.env geladen – auch im Dev-Container.

# Bot-Level (gleiche Regeln wie bei den Slash-Commands) → Dashboard-Rolle
LEVEL_TO_ROLE = {
    PermLevel.MEMBER: "user",
    PermLevel.SUPPORT: "support",
    PermLevel.MOD: "mod",
    PermLevel.ADMIN: "admin",
    PermLevel.DEV: "dev",
    PermLevel.CO_OWNER: "co_owner",
    PermLevel.OWNER: "owner",
}

ROLE_REDIRECT = {
    "owner":    "/admin",
    "co_owner": "/admin",
    "dev":      "/dev",
    "admin":    "/admin",
    "mod":      "/mod",
    "support":  "/mod",
    "user":     "/dashboard",
}

# Dashboard-Action → Key in config.yaml → permissions (gleiche Regeln wie die Slash-Commands)
ACTION_PERMISSION = {
    "WARN": "warn",
    "TIMEOUT": "timeout",
    "KICK": "kick",
    "BAN": "ban",
}

# Rechte beim Einladen: alles für den Serveraufbau, dazu Moderation. Kein Administrator.
INVITE_PERMISSIONS = NEEDED | discord.Permissions(kick_members=True, ban_members=True, moderate_members=True)

MAX_TIMEOUT_MINUTES = 28 * 24 * 60  # Discord erlaubt max. 28 Tage


@dataclass
class Access:
    """Wer ruft gerade welchen Server auf – und was darf er dort?"""
    user: dict
    guild: discord.Guild
    role: str       # Rolle auf DIESEM Server
    bot_dev: bool   # Dev-Rolle auf dem Hauptserver → darf jeden Server ansehen

    @property
    def can_view(self) -> bool:
        return self.bot_dev or role_at_least(self.role, "support")

    @property
    def can_moderate(self) -> bool:
        # Nur die Rolle auf dem Server selbst zählt. Bot-Devs dürfen fremde Server ansehen, nicht moderieren.
        return role_at_least(self.role, "mod")


def check_hierarchy(guild: discord.Guild, moderator: discord.Member, target: discord.Member) -> str | None:
    """Gleiche Schutzregeln wie hardlock_check bei den Slash-Commands.
    Gibt eine Fehlermeldung zurück – oder None, wenn alles okay ist."""
    if target.id == moderator.id:
        return "Du kannst dich nicht selbst moderieren."
    if target.bot:
        return "Bots können nicht moderiert werden."
    if get_user_perm_level(target) >= PermLevel.DEV:
        return "Dieser User ist geschützt (Dev / Owner)."
    if guild.me is None or target.top_role >= guild.me.top_role:
        return "Meine Rolle ist zu niedrig für diese Aktion."
    if moderator.id != guild.owner_id and target.top_role >= moderator.top_role:
        return "User hat gleiche oder höhere Rolle als du."
    return None


def create_api(bot):
    # Env erst HIER lesen (nicht beim Import), dann ist die .env von main.py sicher geladen.
    client_id = os.getenv("DISCORD_CLIENT_ID")
    client_secret = os.getenv("DISCORD_CLIENT_SECRET")
    redirect_uri = os.getenv("DISCORD_REDIRECT_URI")
    session_secret = os.getenv("CHAOSBOT_SESSION_SECRET")

    # Ohne starkes Secret kann man Session-Cookies fälschen → lieber gar nicht starten.
    if not session_secret or len(session_secret) < 32:
        logger.critical("❌ CHAOSBOT_SESSION_SECRET fehlt oder ist kürzer als 32 Zeichen – Dashboard startet NICHT!")
        raise RuntimeError("CHAOSBOT_SESSION_SECRET fehlt/zu kurz")

    app = FastAPI(title="ChaosBot API", docs_url=None, redoc_url=None, openapi_url=None)

    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret,
        https_only=True,
        same_site="lax",
        max_age=12 * 60 * 60,  # 12 Stunden statt 14 Tage
    )

    app.mount("/web/assets", StaticFiles(directory="web/assets"), name="assets")

    @app.middleware("http")
    async def cache_rules(request: Request, call_next):
        """Ohne diese Angabe zeigen Browser nach einem Update noch tagelang die alte Seite."""
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"  # Mitglieder, Logs usw. nie speichern
        elif not request.url.path.endswith(".png"):
            response.headers["Cache-Control"] = "no-cache"  # speichern ja, aber jedes Mal nachfragen
        return response

    # ──────────────────────────────────────────────
    # Helfer
    # ──────────────────────────────────────────────

    async def on_bot(coro, timeout: float = 15):
        """Führt eine Discord-Aktion im Event-Loop des BOTS aus und wartet darauf,
        OHNE das Dashboard zu blockieren."""
        future = asyncio.run_coroutine_threadsafe(coro, bot.loop)
        return await asyncio.wait_for(asyncio.wrap_future(future), timeout)

    def role_in(guild: discord.Guild | None, user_id: int) -> str | None:
        """Aktuelle Rolle auf dem Server. None = kein Mitglied."""
        member = guild.get_member(user_id) if guild else None
        return LEVEL_TO_ROLE[get_user_perm_level(member)] if member else None

    def is_bot_dev(user_id: int) -> bool:
        """Hat der User die Dev-Rolle auf dem HAUPTSERVER? Nur die zählt:
        Owner/Co-Owner ohne Dev-Rolle sehen fremde Server nicht."""
        main_guild = bot.get_guild(config.guild_id)
        member = main_guild.get_member(user_id) if main_guild else None
        dev_role_id = get_guild_config(config.guild_id).get_id("roles", "dev")
        if member is None or not dev_role_id:
            return False
        return any(role.id == dev_role_id for role in member.roles)

    def accessible_guilds(user_id: int) -> list[tuple[discord.Guild, str]]:
        """Alle Server, die dieser User im Dashboard öffnen darf. Server mit Teamrolle zuerst, Hauptserver davor."""
        bot_dev = is_bot_dev(user_id)
        result = []
        for guild in bot.guilds:
            role = role_in(guild, user_id)
            is_staff = role is not None and role_at_least(role, "support")
            main_member = role is not None and guild.id == config.guild_id
            if bot_dev or is_staff or main_member:
                result.append((guild, role or "user"))
        # Der erste Eintrag ist der, der nach dem Login aufgeht
        result.sort(key=lambda e: (not role_at_least(e[1], "support"), e[0].id != config.guild_id, e[0].name.lower()))
        return result

    def current_user(request: Request) -> dict:
        user = request.session.get("user")
        if not user:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return user

    def current_access(request: Request, guild: str | None = None) -> Access:
        """Prüft bei JEDER Anfrage live: Darf der User diesen Server öffnen, und mit welcher Rolle?
        Wer degradiert wird, verliert sofort den Zugriff. Der Server kommt aus ?guild=<ID>."""
        user = current_user(request)
        user_id = int(user["id"])
        guilds = accessible_guilds(user_id)
        if not guilds:
            request.session.clear()
            raise HTTPException(status_code=401, detail="Kein Zugriff (mehr)")

        if guild is None:
            chosen = guilds[0]
        else:
            chosen = next((entry for entry in guilds if str(entry[0].id) == guild), None)
        if chosen is None:
            # Gleiche Antwort für "gibt es nicht" und "darfst du nicht"
            raise HTTPException(status_code=403, detail="Kein Zugriff auf diesen Server")
        return Access(user=user, guild=chosen[0], role=chosen[1], bot_dev=is_bot_dev(user_id))

    def need(minimum_role: str):
        """Seiten zum Ansehen: Rolle auf dem Server – oder Bot-Dev (Fehlersuche)."""
        def checker(access: Access = Depends(current_access)) -> Access:
            if not access.bot_dev and not role_at_least(access.role, minimum_role):
                raise HTTPException(status_code=403, detail="Insufficient permissions")
            return access
        return checker

    def need_moderator(guild: str, access: Access = Depends(current_access)) -> Access:
        """Aktionen: Server MUSS angegeben sein, und Bot-Dev allein reicht nicht."""
        if not access.can_moderate:
            raise HTTPException(status_code=403, detail="Auf diesem Server darfst du nur ansehen, nicht moderieren")
        return access

    def need_bot_dev(user: dict = Depends(current_user)) -> dict:
        if not is_bot_dev(int(user["id"])):
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return user

    # ──────────────────────────────────────────────
    # Öffentlich
    # ──────────────────────────────────────────────

    @app.api_route("/health", methods=["GET", "HEAD"])
    async def health():
        return {"status": "ok"}

    @app.get("/")
    async def root():
        return FileResponse("web/index.html")

    @app.get("/einladen")
    async def invite():
        """Link zum Hinzufügen des Bots. Nimmt die eigene Client-ID, der Dev-Bot lädt also den Dev-Bot ein."""
        params = urlencode({"client_id": client_id, "scope": "bot applications.commands", "permissions": INVITE_PERMISSIONS.value})
        return RedirectResponse(url=f"https://discord.com/oauth2/authorize?{params}")

    @app.get("/vorlagen.json")
    async def templates():
        """Baupläne von /setup serveraufbau für die Vorschau auf der Startseite. Enthält nichts von echten Servern."""
        return [{
            "label": template.label.split(" (")[0],
            "roles": [{"name": r.name, "color": f"#{r.color:06x}"} for r in template.roles],
            "categories": [{
                "name": category.name,
                "channels": [{"name": c.name, "voice": c.voice, "private": c.access in PRIVATE} for c in category.channels],
            } for category in template.layout],
        } for template in TEMPLATES.values()]

    @app.get("/datenschutz")
    async def privacy_page():
        return FileResponse("web/datenschutz.html")

    @app.get("/auth/login")
    async def login(request: Request):
        # Zufälliger "state" schützt davor, dass dir jemand seinen Login unterschiebt
        state = secrets.token_urlsafe(24)
        request.session["oauth_state"] = state
        params = urlencode({
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "identify",
            "state": state,
        })
        return RedirectResponse(url=f"https://discord.com/oauth2/authorize?{params}")

    @app.get("/login")
    async def login_page():
        return FileResponse("web/login.html")

    def panel(request: Request, name: str):
        # Nicht eingeloggt → gar nicht erst die Seite ausliefern
        if not request.session.get("user"):
            return RedirectResponse(url="/login")
        return FileResponse(f"web/{name}.html")

    @app.get("/dashboard")
    async def dashboard_page(request: Request):
        return panel(request, "dashboard")

    @app.get("/admin")
    async def admin_page(request: Request):
        return panel(request, "panel_admin")

    @app.get("/mod")
    async def mod_page(request: Request):
        return panel(request, "panel_mod")

    @app.get("/dev")
    async def dev_page(request: Request):
        user = request.session.get("user")
        if user and not is_bot_dev(int(user["id"])):
            return RedirectResponse(url="/dashboard")
        return panel(request, "panel_dev")

    @app.get("/auth/callback")
    async def auth_callback(request: Request, code: str | None = None, state: str | None = None):
        expected_state = request.session.pop("oauth_state", None)
        if not code or not state or not expected_state or not secrets.compare_digest(state, expected_state):
            raise HTTPException(status_code=400, detail="Ungültiger Login-Versuch – bitte nochmal einloggen")

        async with httpx.AsyncClient(timeout=10) as client:
            token_res = await client.post(
                "https://discord.com/api/oauth2/token",
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            access_token = token_res.json().get("access_token")
            if not access_token:
                raise HTTPException(status_code=400, detail="Login fehlgeschlagen")

            auth_header = {"Authorization": f"Bearer {access_token}"}
            user_res = await client.get("https://discord.com/api/users/@me", headers=auth_header)

        if user_res.status_code != 200:
            raise HTTPException(status_code=400, detail="Login fehlgeschlagen")

        user_data = user_res.json()
        user_id = int(user_data["id"])
        guilds = accessible_guilds(user_id)
        if not guilds:
            logger.warning(f"Dashboard-Login abgelehnt (kein passender Server): {user_id}")
            raise HTTPException(status_code=403, detail="Du hast auf keinem Server mit ChaosBot Zugriff aufs Dashboard")

        # Rollen stehen NICHT in der Session – die werden bei jeder Anfrage live geprüft
        request.session.clear()  # alte Session-Reste weg
        request.session["user"] = {
            "id": user_data["id"],
            "name": user_data["username"],
            "avatar": user_data.get("avatar"),
        }
        return RedirectResponse(url=ROLE_REDIRECT.get(guilds[0][1], "/dashboard"))

    @app.post("/logout")
    async def logout(request: Request):
        request.session.clear()
        return RedirectResponse(url="/login", status_code=303)

    # ──────────────────────────────────────────────
    # Eingeloggt (alle Servermitglieder)
    # ──────────────────────────────────────────────

    @app.get("/api/guilds")
    async def guild_list(user: dict = Depends(current_user)):
        """Server-Auswahl im Dashboard."""
        user_id = int(user["id"])
        bot_dev = is_bot_dev(user_id)
        result = []
        for guild, role in accessible_guilds(user_id):
            access = Access(user=user, guild=guild, role=role, bot_dev=bot_dev)
            panel_url = ROLE_REDIRECT.get(role, "/dashboard")
            if role == "user" and bot_dev:
                panel_url = "/admin"  # Ansicht ohne eigene Rolle
            result.append({
                "id": str(guild.id),
                "name": guild.name,
                "role": role,
                "panel": panel_url,
                "can_moderate": access.can_moderate,
            })
        return {"guilds": result, "bot_dev": bot_dev}

    @app.get("/api/me")
    async def me(access: Access = Depends(current_access)):
        return {**access.user, "role": access.role, "bot_dev": access.bot_dev}

    @app.get("/api/dashboard")
    async def dashboard(access: Access = Depends(current_access)):
        guild = access.guild
        return {
            "server": {"name": guild.name, "users": guild.member_count},
            "stats": {
                "bot": {
                    "status": "ONLINE" if bot.is_ready() else "OFFLINE",
                    "latency": round(bot.latency * 1000),
                }
            },
        }

    # ──────────────────────────────────────────────
    # Staff
    # ──────────────────────────────────────────────

    @app.get("/api/stats")
    async def stats(access: Access = Depends(need("mod"))):
        try:
            from utils.warnings_db import count_guild_warnings

            guild = access.guild
            total_warns = count_guild_warnings(guild.id)

            active_users = sum(
                1 for member in guild.members
                if not member.bot and member.status != discord.Status.offline
            )
            return {"warns": total_warns, "activeUsers": active_users}

        except Exception as e:
            logger.error(f"/api/stats Fehler: {e}")
            return {"warns": 0, "activeUsers": 0, "error": "Interner Fehler"}

    @app.get("/api/users")
    async def users(access: Access = Depends(need("mod"))):
        guild = access.guild

        result = []
        for member in guild.members:
            if member.bot:
                continue
            result.append({
                "id": str(member.id),
                "name": member.display_name,
                "status": str(member.status),
                "role": member.top_role.name if member.top_role else "Member",
                "badges": [],
            })
        return {"users": result}

    def read_last_log_lines(count: int, guild_id: int | None = None) -> list[str]:
        """Neueste Zeilen zuerst. Mit guild_id: nur Zeilen, die eindeutig zu diesem Server gehören.
        Ohne guild_id (nur für Bot-Devs!): alles, mit Servername davor."""
        try:
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            logger.exception("Log-Datei konnte nicht gelesen werden")
            return ["Fehler beim Lesen der Log-Datei"]

        result = []
        for raw in reversed(lines):
            line_guild, text = parse_log_line(raw.strip())
            if not text:
                continue
            if guild_id is not None:
                if line_guild != guild_id:
                    continue
            elif line_guild is not None:
                guild = bot.get_guild(line_guild)
                text = f"[{guild.name if guild else line_guild}] {text}"
            result.append(text)
            if len(result) >= count:
                break
        return result

    # Nur Logs des gewählten Servers (Support+)
    @app.get("/api/logs")
    async def logs(access: Access = Depends(need("support"))):
        return {"logs": read_last_log_lines(50, access.guild.id)}

    # ──────────────────────────────────────────────
    # Einstellungen (gleiche Regeln wie /setup)
    # ──────────────────────────────────────────────

    def can_configure(access: Access) -> bool:
        member = access.guild.get_member(int(access.user["id"]))
        return member is not None and settings_schema.may_configure(member)

    @app.get("/api/settings")
    async def settings(access: Access = Depends(need("admin"))):
        return {**settings_schema.export(access.guild), "can_edit": can_configure(access)}

    @app.post("/api/settings")
    async def save_settings(data: dict, guild: str, access: Access = Depends(current_access)):
        # guild ist Pflicht (wie bei Mod-Aktionen), damit nie der falsche Server geändert wird
        if not can_configure(access):
            raise HTTPException(status_code=403, detail="Auf diesem Server darfst du nichts einstellen")
        changes, module_states, automod = data.get("changes") or {}, data.get("modules") or {}, data.get("automod")
        invites = data.get("automod_invites")
        if (not isinstance(changes, dict) or not isinstance(module_states, dict)
                or any(key not in modules.MODULES or not isinstance(on, bool) for key, on in module_states.items())
                or not (automod is None or isinstance(automod, bool))
                or not (invites is None or isinstance(invites, bool))
                or (automod is not None and access.guild.id == config.guild_id)):
            return {"ok": False, "message": "Ungültige Eingabe", "errors": {}}

        values, errors = settings_schema.validate(access.guild, changes)
        if errors:
            return {"ok": False, "message": "Bitte die markierten Felder prüfen. Es wurde nichts gespeichert.", "errors": errors}
        member = access.guild.get_member(int(access.user["id"]))
        try:
            await on_bot(settings_schema.save(bot, access.guild, member, values, module_states, automod, invites), timeout=30)
        except Exception as e:
            guild_log(access.guild.id).exception(f"Dashboard-Einstellungen: {e}")
            return {"ok": False, "message": "Beim Speichern ist etwas schiefgegangen. Lade die Seite neu.", "errors": {}}
        return {"ok": True, "message": "Gespeichert", "errors": {}}

    @app.post("/api/mod/action")
    async def mod_action(data: dict, access: Access = Depends(need_moderator)):
        from datetime import timedelta
        from discord.utils import utcnow
        from utils.warnings_db import add_warning, count_warnings, save_ban, save_timeout
        from utils.moderation_utils import handle_auto_actions

        action = str(data.get("action", "")).upper()
        reason = str(data.get("reason") or "Kein Grund angegeben (Dashboard)")[:400]

        if action not in ACTION_PERMISSION:
            return {"ok": False, "message": "Unbekannte Action"}

        try:
            target_id = int(data.get("target_id", 0))
            timeout_minutes = int(data.get("timeout_minutes", 0) or 0)
        except (TypeError, ValueError):
            return {"ok": False, "message": "Ungültige Eingabe"}

        guild = access.guild
        moderator = guild.get_member(int(access.user["id"]))
        target = guild.get_member(target_id)
        if not moderator:
            return {"ok": False, "message": "Du bist nicht (mehr) auf dem Server"}
        if not target:
            return {"ok": False, "message": "User nicht gefunden"}

        # 1) Darf DIESER Mod DIESE Aktion? (gleiche Regeln wie /kick, /ban usw.)
        if not has_permission(moderator, ACTION_PERMISSION[action]):
            guild_log(guild.id).warning(f"DASHBOARD BLOCK | {moderator} wollte {action} ohne Berechtigung")
            return {"ok": False, "message": "❌ Dafür hast du keine Berechtigung."}

        # 2) Darf er DIESEN User moderieren? (Rollen-Hierarchie, Schutz für Dev/Owner)
        block_reason = check_hierarchy(guild, moderator, target)
        if block_reason:
            guild_log(guild.id).warning(f"DASHBOARD BLOCK | {moderator} -> {target} | {action} | {block_reason}")
            return {"ok": False, "message": f"❌ {block_reason}"}

        log_channel_id = get_log_channel_id(guild.id, "moderation")

        async def send_log(title: str, description: str, color: discord.Color):
            try:
                await on_bot(log_to_channel(bot, log_channel_id, title, description, color))
            except Exception as e:
                guild_log(guild.id).warning(f"Log Fehler: {e}")

        try:
            if action == "WARN":
                warning_id = add_warning(
                    guild_id=guild.id, user_id=target.id,
                    moderator_id=moderator.id, reason=reason,
                )
                total = count_warnings(guild_id=guild.id, user_id=target.id)
                await send_log(
                    "⚠️ Verwarnung (Dashboard)",
                    f"**Moderator:** {moderator}\n**User:** {target.mention}\n"
                    f"**Verwarnungen gesamt:** {total}\n**Grund:** {reason}",
                    discord.Color.orange(),
                )
                # Gleiche Auto-Aktionen (Timeout/Kick/Ban) wie beim /warn-Command
                await on_bot(handle_auto_actions(
                    bot=bot, guild=guild, moderator=moderator, user=target,
                    total_warnings=total, warning_id=warning_id,
                ))
                guild_log(guild.id).info(f"WARN (Dashboard) | {moderator} -> {target} | {reason} | Total: {total}")
                return {"ok": True, "message": f"✅ {target.name} verwarnt ({total} Verwarnungen gesamt)"}

            if action == "TIMEOUT":
                if not 0 < timeout_minutes <= MAX_TIMEOUT_MINUTES:
                    return {"ok": False, "message": "Timeout: 1 Minute bis 28 Tage"}
                until = utcnow() + timedelta(minutes=timeout_minutes)
                await on_bot(target.timeout(until, reason=reason))
                save_timeout(guild.id, target.id, until, reason)
                await send_log(
                    "⏱️ Timeout (Dashboard)",
                    f"**Moderator:** {moderator}\n**User:** {target.mention}\n"
                    f"**Dauer:** {timeout_minutes}min\n**Grund:** {reason}",
                    discord.Color.gold(),
                )
                guild_log(guild.id).info(f"TIMEOUT (Dashboard) | {moderator} -> {target} | {timeout_minutes}min | {reason}")
                return {"ok": True, "message": f"✅ {target.name} für {timeout_minutes} Minuten in Timeout"}

            if action == "KICK":
                await on_bot(target.kick(reason=reason))
                await send_log(
                    "👢 Kick (Dashboard)",
                    f"**Moderator:** {moderator}\n**User:** {target.name} (ID: {target.id})\n**Grund:** {reason}",
                    discord.Color.orange(),
                )
                guild_log(guild.id).info(f"KICK (Dashboard) | {moderator} -> {target} | {reason}")
                return {"ok": True, "message": f"✅ {target.name} gekickt"}

            if action == "BAN":
                await on_bot(guild.ban(target, reason=reason))
                save_ban(guild.id, target.id, reason)
                await send_log(
                    "🔨 Ban (Dashboard)",
                    f"**Moderator:** {moderator}\n**User:** {target.name} (ID: {target.id})\n**Grund:** {reason}",
                    discord.Color.dark_red(),
                )
                guild_log(guild.id).info(f"BAN (Dashboard) | {moderator} -> {target} | {reason}")
                return {"ok": True, "message": f"✅ {target.name} gebannt"}

        except discord.Forbidden:
            return {"ok": False, "message": "❌ Discord hat die Aktion blockiert (Bot-Rechte prüfen)."}
        except asyncio.TimeoutError:
            return {"ok": False, "message": "❌ Discord hat nicht rechtzeitig geantwortet."}
        except Exception as e:
            guild_log(guild.id).error(f"Mod Action Fehler ({action}): {e}")
            return {"ok": False, "message": "❌ Interner Fehler – siehe Logs."}

    # ──────────────────────────────────────────────
    # Dev
    # ──────────────────────────────────────────────

    @app.get("/api/dev/logs", dependencies=[Depends(need_bot_dev)])
    async def dev_logs():
        return {"logs": read_last_log_lines(100)}

    return app
