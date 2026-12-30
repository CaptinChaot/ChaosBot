# utils/tickets/views.py

import discord
from discord.ui import View, Select, Modal, TextInput, Button, Label, FileUpload

from utils.tickets.constants import TICKET_TYPES


# =========================
# Modal: Ticket Beschreibung
# =========================

class TicketDescriptionModal(Modal):
    def __init__(self, ticket_type: str):
        super().__init__(title="Ticket erstellen")
        self.ticket_type = ticket_type

        self.description = TextInput(
            style=discord.TextStyle.paragraph,
            required=True,
            max_length=1500,
        )
        self.add_item(Label(text="Beschreibe dein Problem", component=self.description))

        self.files = FileUpload(required=False, min_values=0, max_values=5)
        self.add_item(Label(
            text="Screenshots oder Dateien",
            description="Freiwillig, höchstens 5",
            component=self.files,
        ))

    async def on_submit(self, interaction: discord.Interaction):
        # ❗ WICHTIG:
        # discord.Interaction ist __slots__-basiert
        # → KEINE neuen Attribute setzen!
        # Stattdessen: eigenes Event dispatchen

        await interaction.response.defer(ephemeral=True)

        interaction.client.dispatch(
            "ticket_submit",
            interaction,
            {
                "type": self.ticket_type,
                "description": self.description.value,
                "files": list(self.files.values),
            }
        )


# =========================
# Select: Ticket-Typ Auswahl
# =========================

class TicketTypeSelect(Select):
    def __init__(self):
        super().__init__(
            placeholder="Wähle die Art deines Tickets aus …",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(
                    label=data["label"],
                    description=data["description"],
                    value=key
                )
                for key, data in TICKET_TYPES.items()
            ],
            custom_id="ticket_type_select"
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(
            TicketDescriptionModal(self.values[0])
        )


# =========================
# Panel View (öffentlich)
# =========================

class TicketPanelView(View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketTypeSelect())


# =========================
# Buttons im Ticket-Channel
# =========================

class TicketClaimButton(Button):
    def __init__(self):
        super().__init__(
            label="Claim",
            style=discord.ButtonStyle.primary,
            emoji="🖐",
            custom_id="ticket_claim"
        )


class TicketCloseButton(Button):
    def __init__(self):
        super().__init__(
            label="Close",
            style=discord.ButtonStyle.danger,
            emoji="🔒",
            custom_id="ticket_close"
        )


class TicketChannelView(View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketClaimButton())
        self.add_item(TicketCloseButton())
