import discord
from discord.ext import commands
from discord import app_commands

from utils import modules
from utils.logger import logger, guild_log
from utils.config import config
from utils.tickets.views import TicketPanelView, TicketChannelView
from utils.tickets.manager import create_ticket_channel, claim_ticket, close_ticket, delete_ticket, post_ticket_files, tickets_ready
from utils.permissions import get_user_perm_level, PermLevel


class Tickets(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

        # Persistent Views nur EINMAL registrieren
        if not hasattr(bot, "_tickets_views_added"):
            if config.features.get("tickets", False):
                bot.add_view(TicketPanelView())
                bot.add_view(TicketChannelView())
                logger.info("Tickets: Persistent Views registriert")
                bot._tickets_views_added = True
            else:
                logger.info("Tickets: Persistent Views NICHT registriert – Feature deaktiviert")

    async def send_panel(self, channel: discord.abc.Messageable):
        embed = discord.Embed(
            title="🎫 Ticketsystem",
            description=(
                "Bitte wähle aus, **wobei wir dir helfen können**.\n\n"
                "➡️ Wähle eine Kategorie\n"
                "➡️ Beschreibe dein Problem\n"
                "➡️ Ein privater Ticket-Channel wird erstellt"
            ),
            color=discord.Color.blurple()
        )
        await channel.send(embed=embed, view=TicketPanelView())

    # /send_ticket_panel (DEV+)
    @app_commands.command(
        name="send_ticket_panel",
        description="Sendet das Ticket-Panel (DEV/OWNER only)"
    )
    async def send_ticket_panel(self, interaction: discord.Interaction):
        if not config.features.get("tickets", False):
            await interaction.response.send_message("Ticket-System ist deaktiviert.", ephemeral=True)
            return

        if get_user_perm_level(interaction.user) < PermLevel.DEV:
            await interaction.response.send_message("❌ Keine Berechtigung.", ephemeral=True)
            return

        if not tickets_ready(interaction.guild):
            await interaction.response.send_message(
                "❌ Erst die Kategorien mit `/setup tickets` festlegen.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        try:
            await self.send_panel(interaction.channel)

            await interaction.followup.send("✅ Ticket-Panel gesendet.", ephemeral=True)

        except Exception as e:
            guild_log(interaction.guild_id).exception(f"Fehler beim Senden des Panels: {e}")
            await interaction.followup.send(f"❌ Fehler: {str(e)[:100]}", ephemeral=True)

    # /sync_tickets (OWNER)
    @app_commands.command(
        name="sync_tickets",
        description="Synchronisiert alle Slash Commands (Bot-Besitzer)"
    )
    async def sync_tickets(self, interaction: discord.Interaction):
        if not config.features.get("tickets", False):
            await interaction.response.send_message("Ticket-System deaktiviert.", ephemeral=True)
            return

        # Commands gelten jetzt für alle Server → nur der Bot-Besitzer
        if not await self.bot.is_owner(interaction.user):
            await interaction.response.send_message("❌ Nur der Bot-Besitzer.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        try:
            synced = await self.bot.tree.sync()
            await modules.sync(self.bot, interaction.guild_id, force=True)
            await interaction.followup.send(f"✅ {len(synced)} Commands synchronisiert.", ephemeral=True)
        except Exception as e:
            guild_log(interaction.guild_id).exception(f"Sync-Fehler: {e}")
            await interaction.followup.send(f"❌ Sync fehlgeschlagen: {str(e)[:100]}", ephemeral=True)

    # EVENT: Ticket-Submit (aus Modal)
    @commands.Cog.listener()
    async def on_ticket_submit(self, interaction: discord.Interaction, data: dict):
        if not config.features.get("tickets", False):
            await interaction.followup.send("Ticket-System deaktiviert.", ephemeral=True)
            return

        try:
            channel = await create_ticket_channel(
                bot=self.bot,
                guild=interaction.guild,
                user=interaction.user,
                ticket_type=data["type"],
                description=data["description"],
            )
            if not channel:
                await interaction.followup.send(
                    "❌ Du hast bereits die maximale Anzahl offener Tickets "
                    "oder dieses Ticket-Typ ist bereits offen.",
                    ephemeral=True
                )
                return
            
            await channel.send(
                "Support kann das Ticket jetzt **claimen** oder **schließen**:",
                view=TicketChannelView()
            )
            await post_ticket_files(channel, data.get("files", []))

            await interaction.followup.send(f"✅ Ticket erstellt: {channel.mention}", ephemeral=True)

        except discord.Forbidden as e:
            guild_log(interaction.guild_id).error(f"Forbidden bei Ticket-Erstellung: {e}")
            await interaction.followup.send("❌ Bot fehlen Rechte (Manage Channels?).", ephemeral=True)

        except discord.HTTPException as e:
            guild_log(interaction.guild_id).error(f"HTTP-Fehler bei Ticket: {e}")
            await interaction.followup.send(f"❌ Discord-Fehler: {e}", ephemeral=True)

        except Exception as e:
            guild_log(interaction.guild_id).exception(f"Ticket-Submit Fehler: {e}")
            await interaction.followup.send(f"❌ Fehler: {str(e)[:100]}", ephemeral=True)

    # COMPONENTS: Claim / Close Buttons
    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component:
            return

        custom_id = interaction.data.get("custom_id")
        if custom_id not in ("ticket_claim", "ticket_close"):
            return

        if not config.features.get("tickets", False):
            await interaction.response.send_message("Ticket-System deaktiviert.", ephemeral=True)
            return

        try:
            if not interaction.response.is_done():
                await interaction.response.defer(ephemeral=True)

            success = False  # Flag: Wurde Claim/Close wirklich durchgeführt?

            if custom_id == "ticket_claim":
                success = await claim_ticket(
                    bot=self.bot,
                    channel=interaction.channel,
                    claimer=interaction.user
                )
                if success:
                    await interaction.followup.send("✅ Ticket geclaimed.", ephemeral=True)

            elif custom_id == "ticket_close":
                result = await close_ticket(
                    bot=self.bot,
                    channel=interaction.channel,
                    closed_by=interaction.user
                )
                if result == "saved":
                    # Erst antworten, dann löschen – danach gibt es den Channel nicht mehr
                    await interaction.followup.send("✅ Verlauf gespeichert.", ephemeral=True)
                    await delete_ticket(interaction.channel, interaction.user)
                elif result == "busy":
                    await interaction.followup.send("⏳ Dieses Ticket wird gerade schon geschlossen.", ephemeral=True)
                elif result == "archived":
                    await interaction.followup.send(
                        "🗂 Der Verlauf konnte nicht gespeichert werden, deshalb wurde das Ticket nur archiviert. "
                        "Meist fehlt der Log-Channel, mir fehlen dort Rechte, oder ein Anhang ist zu groß.", ephemeral=True)

        except PermissionError as perm_err:
            guild_log(interaction.guild_id).info(f"Kein Claim/Close möglich – fehlende Berechtigung: {perm_err}")
            await interaction.followup.send(
                f"❌ {str(perm_err)} – Du brauchst Support+ Rechte.",
                ephemeral=True
            )

        except Exception as e:
            guild_log(interaction.guild_id).exception(f"Ticket-Button Fehler ({custom_id}): {e}")
            if not interaction.response.is_done():
                await interaction.response.send_message(f"❌ Unerwarteter Fehler: {str(e)[:100]}", ephemeral=True)
            else:
                await interaction.followup.send(f"❌ Fehler: {str(e)[:100]}", ephemeral=True)


async def setup(bot: commands.Bot):
    if config.features.get("tickets", False):
        await bot.add_cog(Tickets(bot))
        logger.info("Tickets-Cog geladen")
    else:
        logger.info("Tickets-Cog NICHT geladen – Feature deaktiviert")