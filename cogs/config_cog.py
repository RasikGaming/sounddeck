"""Per-guild /config dashboard for SoundDeck (live-applied to active player)."""
import discord
from discord import app_commands
from discord.ext import commands
from utils.database import db
from utils.permissions import check_cooldown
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
        accent_color="Server hex color (e.g. #FF344E) or 'reset'",
        default_volume="Default volume (0-250)",
        default_dsp="Default audio preset",
        always_on_247="Stay connected 24/7 (true/false)",
        sponsorblock="Skip non-music YouTube intros/outros in Lavalink mode (true/false)",
        dj_role="Role allowed to control playback",
        clear_dj="Clear DJ role restriction (true/false)",
        request_channel="Lock /play commands to a specific channel",
        clear_channel="Clear request-channel lock (true/false)",
        prefix="Custom text prefix (1-5 chars)",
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
        clear_dj: bool = False,
        request_channel: discord.TextChannel = None,
        clear_channel: bool = False,
        prefix: str = None,
    ):
        """View or update server music settings (Manage Server required to edit)."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        mutating = any(
            x is not None for x in (accent_color, default_volume, default_dsp, always_on_247, sponsorblock, dj_role, request_channel, prefix)
        ) or clear_dj or clear_channel

        if mutating:
            if not ctx.author.guild_permissions.manage_guild:
                card = StudioCardLayout(b, f"{b.symbol} PERMISSION REQUIRED", "You need **Manage Server** permission to edit settings.", color=b.error_color)
                return await (ctx.send(view=card, ephemeral=True) if ctx.interaction else ctx.send(view=card, delete_after=5))
            updates = {}
            if accent_color:
                if accent_color.strip().lower() == "reset":
                    updates["accent_color"] = ""
                else:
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
            if clear_dj:
                updates["dj_role_id"] = 0
            elif dj_role is not None:
                updates["dj_role_id"] = dj_role.id
            if clear_channel:
                updates["request_channel_id"] = 0
            elif request_channel is not None:
                updates["request_channel_id"] = request_channel.id
            if prefix is not None and 1 <= len(prefix.strip()) <= 5:
                updates["prefix"] = prefix.strip()

            gs = await db.update_guild_settings(ctx.guild.id, **updates)
            player = getattr(self.bot, "_players", {}).get(ctx.guild.id)
            if updates.get("accent_color"):
                ok_cd, rem = check_cooldown("cfg_theme", ctx.guild.id, 30.0)
                if not ok_cd:
                    card = StudioCardLayout(b, f"{b.symbol} COOLDOWN", f"Wait `{rem}s` before changing theme colors again.", color=b.error_color)
                    return await (ctx.send(view=card, ephemeral=True) if ctx.interaction else ctx.send(view=card, delete_after=5))
                hex_u = updates["accent_color"].lstrip("#").upper()
                if hasattr(self.bot, "ensure_guild_theme_emojis"):
                    try:
                        emojis = await self.bot.ensure_guild_theme_emojis(hex_u)
                        if player and emojis:
                            player.guild_emojis = dict(emojis)
                            player.guild_accent_hex = hex_u
                    except Exception as e:
                        print(f"[config] Emoji theme error: {e}", flush=True)
            if player:
                await player.apply_guild_settings(force=("default_volume" in updates or "default_dsp" in updates))
                if "accent_color" in updates and player.controller_message:
                    try:
                        await player.controller_message.delete()
                    except discord.HTTPException:
                        pass
                    player.controller_message = None
                if "default_volume" in updates:
                    await player.set_volume(player.volume)
                if "default_dsp" in updates and player.current:
                    await player.set_dsp(player.dsp_mode)
                if "sponsorblock" in updates and hasattr(player, "sync_sponsorblock"):
                    await player.sync_sponsorblock(enabled=player.sponsorblock_enabled)
                music_cog = self.bot.get_cog("MusicCog")
                if music_cog and player.current and player._controller_ctx:
                    await music_cog._update_controller(player._controller_ctx, player)
        else:
            gs = await db.get_guild_settings(ctx.guild.id)

        accent = discord.Color(int(gs["accent_color"].lstrip("#"), 16)) if gs["accent_color"] else b.color
        role_txt = f"<@&{gs['dj_role_id']}>" if gs["dj_role_id"] else "`Everyone in VC`"
        ch_txt = f"<#{gs['request_channel_id']}>" if gs["request_channel_id"] else "`Any channel`"
        body = (
            f"**Accent Color:** `{gs['accent_color'] or 'Default'}`  |  **Prefix:** `{gs['prefix'] or b.prefix}`\n"
            f"**Default Volume:** `{gs['default_volume']}%`  |  **Default DSP:** `{gs['default_dsp']}`\n"
            f"**24/7 Mode:** `{'On' if gs['always_on_247'] else 'Off'}`  |  **SponsorBlock:** `{'On' if gs['sponsorblock'] else 'Off'}`\n"
            f"**DJ Role:** {role_txt}  |  **Request Channel:** {ch_txt}"
        )
        card = StudioCardLayout(b, f"{b_ico(b, 'dsp', '*')}  {b.symbol} SERVER CONFIGURATION", body, color=accent)
        await (ctx.send(view=card, ephemeral=True) if ctx.interaction else ctx.send(view=card, delete_after=25))


async def setup(bot):
    await bot.add_cog(ConfigCog(bot))
