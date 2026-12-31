"""Formular-Bausteine, die mehrere Cogs benutzen."""
import discord

from utils.logger import guild_log


class TextModal(discord.ui.Modal):
    """Formular für Text. Danach geht es in `done(interaction, *texte)` weiter, das die Antwort für den User zurückgibt."""
    def __init__(self, title: str, fields: list[discord.ui.Label], done):
        super().__init__(title=title)
        self.done = done
        self.inputs = [label.component for label in fields]
        for label in fields:
            self.add_item(label)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(await self.done(interaction, *(i.value.strip() for i in self.inputs)), ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        guild_log(interaction.guild_id).error(f"Fehler im Formular „{self.title}“: {error}", exc_info=error)
        try:
            await interaction.followup.send("❌ Ein interner Fehler ist aufgetreten.", ephemeral=True)
        except discord.HTTPException:
            pass


def text_field(label: str, max_length: int, *, long: bool = True, default: str | None = None,
               hint: str | None = None, required: bool = True) -> discord.ui.Label:
    """label: höchstens 45 Zeichen, hint: höchstens 100 (Vorgabe von Discord)."""
    style = discord.TextStyle.paragraph if long else discord.TextStyle.short
    return discord.ui.Label(text=label, description=hint, component=discord.ui.TextInput(
        style=style, max_length=max_length, default=default, required=required))
