"""Owner-only /config dashboard: 1 global hex color per bot + per-server DJ/volume/DSP/24-7/channel."""
import discord
from discord import app_commands
from discord.ext import commands
from utils.audio_source import DSP_PRESETS
from utils.database import db
from utils.permissions import check_cooldown, is_bot_owner
from utils.player_ui import StudioCardLayout, b_ico


class ConfigCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @property
    def brand(self):
        return self.bot.brand

    @commands.hybrid_command(name="config", aliases=["settings", "setup"])
    @app_commands.describe(
        accent_color="Global bot hex color (e.g. #FF344E) applied to the whole bot",
        default_volume="Default volume (0-250)",
        default_dsp="Default audio preset",
        always_on_247="Stay connected 24/7 (true/false)",
        sponsorblock="Skip non-music YouTube intros/outros in Lavalink mode (true/false)",
        dj_role="Role allowed to control playback",
        clear_dj="Clear DJ role restriction (true/false)",
        request_channel="Lock /play, /import, /playliked to a specific channel",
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
        """View or update bot/server settings (Bot Owner IDs only)."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        if not await is_bot_owner(self.bot, ctx.author):
            card = StudioCardLayout(b, f"{b.symbol} OWNER ONLY", "Only configured **Bot Owner IDs** can access `/config`.", color=b.error_color)
            return await (ctx.send(view=card, ephemeral=True) if ctx.interaction else ctx.send(view=card, delete_after=5))
        if not ctx.guild:
            card = StudioCardLayout(b, f"{b.symbol} SERVER ONLY", "Run `/config` inside a server.", color=b.error_color)
            return await (ctx.send(view=card, ephemeral=True) if ctx.interaction else ctx.send(view=card, delete_after=5))

        mutating = any(
            x is not None for x in (accent_color, default_volume, default_dsp, always_on_247, sponsorblock, dj_role, request_channel, prefix)
        ) or clear_dj or clear_channel

        updates = {}
        global_hex_changed = False
        if mutating:
            if accent_color:
                clean = accent_color.strip().lstrip("#").removeprefix("0x")
                if not (len(clean) == 6 and all(c in "0123456789abcdefABCDEF" for c in clean)):
                    card = StudioCardLayout(b, f"{b.symbol} INVALID HEX COLOR", "Provide a 6-digit hex color like `#FF344E`.", color=b.error_color)
                    return await (ctx.send(view=card, ephemeral=True) if ctx.interaction else ctx.send(view=card, delete_after=5))
                ok_cd, rem = check_cooldown("cfg_theme", self.bot.brand.slot, 15.0)
                if not ok_cd:
                    card = StudioCardLayout(b, f"{b.symbol} COOLDOWN", f"Wait `{rem}s` before updating the bot theme again.", color=b.error_color)
                    return await (ctx.send(view=card, ephemeral=True) if ctx.interaction else ctx.send(view=card, delete_after=5))
                hex_u = clean.upper()
                await db.update_guild_settings(0, accent_color=f"#{hex_u}")
                if hasattr(self.bot, "apply_bot_theme"):
                    await self.bot.apply_bot_theme(hex_u)
                global_hex_changed = True
            if default_volume is not None:
                updates["default_volume"] = max(0, min(250, default_volume))
            if default_dsp:
                dsp_key = default_dsp.strip().lower()
                if dsp_key not in DSP_PRESETS:
                    card = StudioCardLayout(b, f"{b.symbol} INVALID DSP", f"Choose one of: `{', '.join(DSP_PRESETS.keys())}`.", color=b.error_color)
                    return await (ctx.send(view=card, ephemeral=True) if ctx.interaction else ctx.send(view=card, delete_after=5))
                updates["default_dsp"] = dsp_key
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
            if prefix is not None:
                pfx_clean = prefix.strip()
                if not (1 <= len(pfx_clean) <= 5):
                    card = StudioCardLayout(b, f"{b.symbol} INVALID PREFIX", "Prefix must be between 1 and 5 characters.", color=b.error_color)
                    return await (ctx.send(view=card, ephemeral=True) if ctx.interaction else ctx.send(view=card, delete_after=5))
                updates["prefix"] = pfx_clean

        gs = await db.update_guild_settings(ctx.guild.id, **updates) if updates else await db.get_guild_settings(ctx.guild.id)

        if global_hex_changed:
            music_cog = self.bot.get_cog("MusicCog")
            for p in list(getattr(self.bot, "_players", {}).values()):
                p.guild_accent_color = b.color
                p.guild_accent_hex = b.hex_color.lstrip("#")
                p.guild_emojis = {}
                p.guild_banner_path = ""
                if p.controller_message:
                    try:
                        await p.controller_message.delete()
                    except discord.HTTPException:
                        pass
                    p.controller_message = None
                if music_cog and p.current and p._controller_ctx:
                    await music_cog._update_controller(p._controller_ctx, p)
        elif updates:
            player = getattr(self.bot, "_players", {}).get(ctx.guild.id)
            if player:
                await player.apply_guild_settings(force=("default_volume" in updates or "default_dsp" in updates))
                if "default_volume" in updates:
                    await player.set_volume(player.volume)
                if "default_dsp" in updates and player.current:
                    await player.set_dsp(player.dsp_mode)
                if "sponsorblock" in updates and hasattr(player, "sync_sponsorblock"):
                    await player.sync_sponsorblock(enabled=player.sponsorblock_enabled)
                music_cog = self.bot.get_cog("MusicCog")
                if music_cog and player.current and player._controller_ctx:
                    await music_cog._update_controller(player._controller_ctx, player)

        role_txt = f"<@&{gs['dj_role_id']}>" if gs["dj_role_id"] else "`Everyone in VC`"
        ch_txt = f"<#{gs['request_channel_id']}>" if gs["request_channel_id"] else "`Any channel`"
        body = (
            f"**Bot Theme Hex (Global):** `{b.hex_color}`  |  **Prefix:** `{gs['prefix'] or b.prefix}`\n"
            f"**Default Volume:** `{gs['default_volume']}%`  |  **Default DSP:** `{gs['default_dsp']}`\n"
            f"**24/7 Mode:** `{'On' if gs['always_on_247'] else 'Off'}`  |  **SponsorBlock:** `{'On' if gs['sponsorblock'] else 'Off'}`\n"
            f"**DJ Role:** {role_txt}  |  **Request Channel:** {ch_txt}"
        )
        card = StudioCardLayout(b, f"{b_ico(b, 'dsp', '*')}  {b.symbol} BOT CONFIGURATION", body, color=b.color)
        await (ctx.send(view=card, ephemeral=True) if ctx.interaction else ctx.send(view=card, delete_after=25))


async def setup(bot):
    await bot.add_cog(ConfigCog(bot))
