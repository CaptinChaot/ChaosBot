import re
import discord
import time
from collections import defaultdict
from discord.ext import commands
from utils.config import config
from utils.guild_config import get_guild_config, get_log_channel_id
from utils.logger import log_to_channel, guild_log
from utils.warnings_db import add_warning, count_warnings
from utils.moderation_utils import handle_auto_actions
from utils.permissions import get_user_perm_level, PermLevel

# discord.gg/abc, discord.com/invite/abc, discordapp.com/invite/abc (Groß-/Kleinschreibung zählt nur beim Code)
INVITE_LINK = re.compile(r"(?:discord\.gg(?:/invite)?|discord(?:app)?\.com/invite)/+([a-z0-9-]{2,100})", re.IGNORECASE)
INVITE_CACHE_SECONDS = 600
MAX_INVITES = 5  # mehr verschiedene Links in einer Nachricht sind auf jeden Fall Werbung


class AutoHandler(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.automod_cfg = config.automod
        # Spam-Tracking: {guild_id: {user_id: [timestamps]}}
        self._spam_tracker: dict[int, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
        # Einladungscode → (Server-ID, gemerkt bis). Sonst fragt der Bot bei jeder Nachricht neu bei Discord nach.
        self._invites: dict[str, tuple[int | None, float]] = {}

    # ─────────────────────────────────────────
    # Haupt-Listener
    # ─────────────────────────────────────────

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        await self._handle_message(message)

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent):
        # "raw", damit auch alte Nachrichten geprüft werden, die der Bot nicht mehr im Speicher hat.
        # Ohne edited_at war es keine echte Bearbeitung (z.B. lädt Discord nur eine Link-Vorschau nach).
        if payload.message.edited_at is None:
            return
        await self._handle_message(payload.message, edited=True)

    async def _handle_message(self, message: discord.Message, edited: bool = False):
        if message.author.bot:
            return
        # Webhooks und Nachrichten von Leuten, die schon weg sind, haben keine Mitglieds-Daten
        if not message.guild or not isinstance(message.author, discord.Member):
            return
        if not get_guild_config(message.guild.id).automod_enabled:
            return

        member = message.author

        # Staff überspringen (Supporter+)
        if get_user_perm_level(member) >= PermLevel.SUPPORT:
            return

        triggered, reason = self._check_message(message, member, check_spam=not edited)
        if not triggered and get_guild_config(message.guild.id).automod_invites and await self._has_foreign_invite(message):
            triggered, reason = True, "Einladung zu einem anderen Server"
        if not triggered:
            return

        # Nachricht löschen
        try:
            await message.delete()
        except (discord.Forbidden, discord.NotFound):
            pass

        await self._auto_warn(message, member, reason)

    # ─────────────────────────────────────────
    # Check-Logik
    # ─────────────────────────────────────────

    def _check_message(self, message: discord.Message, member: discord.Member, check_spam: bool = True) -> tuple[bool, str]:
        # 1. Blacklist
        blacklist_cfg = self.automod_cfg.get("blacklist", {})
        if blacklist_cfg.get("enabled", False):
            words = blacklist_cfg.get("words", [])
            content_lower = message.content.lower()
            for word in words:
                if word.lower() in content_lower:
                    return True, f"Verbotenes Wort erkannt"

        # 2. Caps
        caps_cfg = self.automod_cfg.get("caps", {})
        if caps_cfg.get("enabled", False):
            content = message.content
            min_length = caps_cfg.get("min_length", 10)
            threshold = caps_cfg.get("threshold", 70)
            if len(content) >= min_length:
                letters = [c for c in content if c.isalpha()]
                if letters:
                    caps_ratio = sum(1 for c in letters if c.isupper()) / len(letters) * 100
                    if caps_ratio >= threshold:
                        return True, f"Zu viele Großbuchstaben ({caps_ratio:.0f}%)"

        # 3. Spam
        spam_cfg = self.automod_cfg.get("spam", {})
        if check_spam and spam_cfg.get("enabled", False):
            limit = spam_cfg.get("message_limit", 5)
            window = spam_cfg.get("time_window", 5)
            now = time.time()

            tracker = self._spam_tracker[message.guild.id][member.id]
            tracker.append(now)

            self._spam_tracker[message.guild.id][member.id] = [
                t for t in tracker if now - t <= window
            ]

            if len(self._spam_tracker[message.guild.id][member.id]) >= limit:
                self._spam_tracker[message.guild.id][member.id] = []
                return True, f"Spam ({limit} Nachrichten in {window}s)"

        return False, ""

    # ─────────────────────────────────────────
    # Fremde Einladungen
    # ─────────────────────────────────────────

    async def _has_foreign_invite(self, message: discord.Message) -> bool:
        # Weitergeleitete Nachrichten haben ihren Text nicht in content, sondern in message_snapshots
        text = "\n".join([message.content, *(snapshot.content for snapshot in message.message_snapshots)])
        codes = list(dict.fromkeys(INVITE_LINK.findall(text)))
        if len(codes) > MAX_INVITES:
            return True
        for code in codes:
            guild_id = await self._invite_guild(code)
            if guild_id is not None and guild_id != message.guild.id:
                return True
        return False

    async def _invite_guild(self, code: str) -> int | None:
        """Server-ID hinter der Einladung. 0 = Gruppenchat, None = abgelaufen oder nicht prüfbar (dann keine Strafe)."""
        guild_id, until = self._invites.get(code, (None, 0.0))
        if time.time() < until:
            return guild_id
        try:
            invite = await self.bot.fetch_invite(code, with_counts=False)
            guild_id = invite.guild.id if invite.guild else 0
        except discord.NotFound:
            guild_id = None
        except discord.HTTPException:
            return None  # Discord hat gerade ein Problem → nicht merken, beim nächsten Mal neu fragen
        if len(self._invites) > 1000:
            self._invites.clear()
        self._invites[code] = (guild_id, time.time() + INVITE_CACHE_SECONDS)
        return guild_id

    # ─────────────────────────────────────────
    # Auto-Warn
    # ─────────────────────────────────────────

    async def _auto_warn(self, message: discord.Message, member: discord.Member, reason: str):
        guild = message.guild

        warning_id = add_warning(
            guild_id=guild.id,
            user_id=member.id,
            moderator_id=self.bot.user.id,
            reason=f"[AutoMod] {reason}",
        )
        total_warnings = count_warnings(guild_id=guild.id, user_id=member.id)

        guild_log(member.guild.id).info(f"[AutoMod] WARN | {member} | Grund: {reason} | Total: {total_warnings}")

        # DM an User
        try:
            await member.send(
                f"⚠️ **Automatische Verwarnung auf {guild.name}**\n"
                f"**Grund:** {reason}\n"
                f"Bitte halte dich an die Serverregeln."
            )
        except discord.Forbidden:
            pass

        # Modlog
        channel_id = get_log_channel_id(guild.id, "moderation")
        if channel_id:
            await log_to_channel(
                self.bot,
                channel_id,
                "🤖 AutoMod Verwarnung",
                f"**User:** {member.mention} ({member.id})\n"
                f"**Grund:** {reason}\n"
                f"**Verwarnungen gesamt:** {total_warnings}",
                discord.Color.orange()
            )

        # Auto-Aktionen via gemeinsame Funktion
        await handle_auto_actions(
            bot=self.bot,
            guild=guild,
            moderator=guild.me,
            user=member,
            total_warnings=total_warnings,
            warning_id=warning_id,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(AutoHandler(bot))