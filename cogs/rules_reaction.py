import discord
from discord.ext import commands
from utils.guild_config import get_guild_config
from utils.logger import guild_log


class RulesReaction(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        if payload.guild_id is None or payload.member is None or payload.member.bot:
            return
        if str(payload.emoji) != "✅":
            return

        # Nur auf der Regel-Nachricht DIESES Servers
        guild_cfg = get_guild_config(payload.guild_id)
        rules_message_id = guild_cfg.get_id("rules", "message_id")
        rules_channel_id = guild_cfg.get_id("channels", "rules_channel")
        if not rules_message_id or payload.message_id != rules_message_id:
            return
        if payload.channel_id != rules_channel_id:
            return

        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return

        reaction_role_key = guild_cfg.rules.get("reaction_role") or ""
        role_id = guild_cfg.get_id("roles", reaction_role_key)
        if not role_id:
            guild_log(guild.id).error(f"[RulesReaction] Rolle '{reaction_role_key}' auf {guild.name} nicht eingerichtet.")
            return

        role = guild.get_role(role_id)
        if role is None:
            guild_log(payload.guild_id).error(f"[RulesReaction] Rolle ID {role_id} nicht auf dem Server gefunden.")
            return

        member = payload.member

        # Rolle vergeben
        try:
            await member.add_roles(role, reason="Regeln akzeptiert ✅")
            guild_log(payload.guild_id).info(f"[RulesReaction] {member} hat Rolle '{role.name}' erhalten.")
        except discord.Forbidden:
            guild_log(payload.guild_id).error("[RulesReaction] Keine Berechtigung – 'Rollen verwalten' Permission prüfen.")
        except discord.HTTPException as e:
            guild_log(payload.guild_id).error(f"[RulesReaction] HTTP Fehler: {e}")

        # Reaction entfernen
        try:
            channel = guild.get_channel(rules_channel_id)
            message = await channel.fetch_message(rules_message_id)
            await message.remove_reaction(payload.emoji, member)
        except Exception as e:
            guild_log(payload.guild_id).warning(f"[RulesReaction] Reaction konnte nicht entfernt werden: {e}")


async def setup(bot: commands.Bot):
    await bot.add_cog(RulesReaction(bot))