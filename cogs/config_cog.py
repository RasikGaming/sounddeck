"""Per-guild /config dashboard for SoundDeck."""
import discord
from discord import app_commands
from discord.ext import commands
from utils.database import db
from utils.audio_source import DSP_PRESETS
from utils.player_ui import StudioCardLayout, b_ico


class ConfigCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @property
    def brand(self):
        return self.bot.brand

    @commands.hybrid_command(name="config", aliases=["settings", "setup"])
    @app_commands.describe(
        accent_color="Server hex color (e.g. #FF344E)",
        default_volume="Default volume (0-250)",
        default_dsp="Default audio preset",
        always_on_247="Stay connected 24/7 (true/false)",
        sponsorblock="Skip non-music YouTube intros/outros in Lavalink mode (true/false)",
        dj_role="Role allowed to control playback",
        prefix="Custom text prefix (when prefix mode is enabled)",
    )
    @app_commands.choices(default_dsp=[app_commands.Choice(name=v[0], value=k) for k, v in DSP_PRESETS.items()])
    async def config_cmd(
        self,
        ctx: commands.Context,
        accent_color: str = None,
        default_volume: int = None,
        default_dsp: str = None,
        always_on_247: bool = None,
        sponsorblock: bool = None,
        dj_role: discord.Role = None,
        prefix: str = None,
    ):
        """View or update server music settings (Manage Server required to edit)."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        updates = {}
        if any(x is not None for x in (accent_color, default_volume, default_dsp, always_on_247, sponsorblock, dj_role, prefix)):
            if not ctx.author.guild_permissions.manage_guild:
                card = StudioCardLayout(b, f"{b.symbol} PERMISSION REQUIRED", "You need **Manage Server** permission to edit settings.", color=b.error_color)
                return await (ctx.send(view=card, ephemeral=True) if ctx.interaction else ctx.send(view=card, delete_after=5))
            if accent_color:
                clean = accent_color.strip().lstrip("#").removeprefix("0x")
                if len(clean) == 6 and all(c in "0123456789abcdefABCDEF" for c in clean):
                    updates["accent_color"] = f"#{clean.upper()}"
            if default_volume is not None:
                updates["default_volume"] = max(0, min(250, default_volume))
            if default_dsp and default_dsp in DSP_PRESETS:
                updates["default_dsp"] = default_dsp
            if always_on_247 is not None:
                updates["always_on_247"] = bool(always_on_247)
            if sponsorblock is not None:
                updates["sponsorblock"] = bool(sponsorblock)
            if dj_role is not None:
                updates["dj_role_id"] = dj_role.id
            if prefix is not None and 1 <= len(prefix.strip()) <= 5:
                updates["prefix"] = prefix.strip()
            gs = await db.update_guild_settings(ctx.guild.id, **updates)
        else:
            gs = await db.get_guild_settings(ctx.guild.id)

        role_txt = f"<@&{gs['dj_role_id']}>" if gs["dj_role_id"] else "`Everyone in VC`"
        body = (
            f"**Accent Color:** `{gs['accent_color'] or 'Default'}`  |  **Prefix:** `{gs['prefix'] or b.prefix}`\n"
            f"**Default Volume:** `{gs['default_volume']}%`  |  **Default DSP:** `{gs['default_dsp']}`\n"
            f"**24/7 Mode:** `{'On' if gs['always_on_247'] else 'Off'}`  |  **SponsorBlock:** `{'On' if gs['sponsorblock'] else 'Off'}`\n"
            f"**DJ Role:** {role_txt}"
        )
        card = StudioCardLayout(b, f"{b_ico(b, 'dsp', '*')}  {b.symbol} SERVER CONFIGURATION", body)
        await (ctx.send(view=card, ephemeral=True) if ctx.interaction else ctx.send(view=card, delete_after=25))


async def setup(bot):
    await bot.add_cog(ConfigCog(bot))
