"""
SoundDeck v1.2.11 — Unified Launcher (single | fleet | public) & Zero-CDN Asset Engine
"""

import os
import sys
import glob
import json
import time
import socket
import asyncio
import inspect

if sys.platform == "win32":
    import ctypes
    ctypes.windll.winmm.timeBeginPeriod(1)
else:
    os.environ.setdefault("TZ", os.environ.get("TIMEZONE", "UTC"))
    if hasattr(time, "tzset"):
        time.tzset()
    try:
        import uvloop
        uvloop.install()
        print("[startup] Linux uvloop enabled.", flush=True)
    except ImportError:
        pass

import aiohttp

_orig_tcp_init = aiohttp.TCPConnector.__init__


def _fast_ipv4_tcp_init(self, *args, **kwargs):
    kwargs["family"] = socket.AF_INET
    kwargs["ttl_dns_cache"] = 3600
    kwargs["keepalive_timeout"] = 120.0
    if "resolver" not in kwargs or kwargs["resolver"] is None:
        kwargs["resolver"] = aiohttp.ThreadedResolver()
    _orig_tcp_init(self, *args, **kwargs)


aiohttp.TCPConnector.__init__ = _fast_ipv4_tcp_init

import discord
from discord import ui
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()

try:
    import wavelink
except ImportError:
    wavelink = None

from cv2_audio_deck import generate_color_pack, sync_application_emojis
from uni_music_links import close_sessions
from utils.config import ALLOWED_GUILD_IDS, AUDIO_BACKEND, BOT_MODE, ENABLE_PREFIX_COMMANDS, MAX_CUSTOM_THEMES, BotBrandConfig
from utils.database import db
from utils.ffmpeg_setup import get_ffmpeg_executable

_SYNCED_SLOTS: set[int] = set()
_ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
_BASE_BOT_CLS = commands.AutoShardedBot if BOT_MODE == "public" else commands.Bot


async def _is_internet_reachable() -> bool:
    loop = asyncio.get_running_loop()

    def _probe():
        for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53), ("discord.com", 443)):
            try:
                with socket.create_connection((host, port), timeout=3):
                    return True
            except OSError:
                continue
        return False

    return await loop.run_in_executor(None, _probe)


async def _wait_for_internet():
    warned = False
    while True:
        if await _is_internet_reachable():
            if warned:
                await asyncio.sleep(3)
            return
        if not warned:
            print("[watchdog] Network outage detected. Holding process alive...", flush=True)
            warned = True
        await asyncio.sleep(5)


def _emoji_manifest(theme: str) -> dict[str, tuple[str, str]]:
    return {
        "eq_live": (f"eq_{theme}", f"eq_{theme}.gif"),
        "eq_mono": ("eq_mono", "eq_mono.gif"),
        "loading": (f"load_{theme}", f"load_{theme}.gif"),
        "knob": (f"knob_{theme}", f"knob_{theme}.png"),
        "knob_mono": ("knob_mono", "knob_mono.png"),
        "prev": ("btn_prev", "btn_prev.png"),
        "play": ("btn_play", "btn_play.png"),
        "pause": ("btn_pause", "btn_pause.png"),
        "skip": ("btn_skip", "btn_skip.png"),
        "stop": ("btn_stop", "btn_stop.png"),
        "like_off": ("btn_like_off", "btn_like_off.png"),
        "like_on": ("btn_like_on", "btn_like_on.png"),
        "loop": ("btn_loop", "btn_loop.png"),
        "shuffle": ("btn_shuffle", "btn_shuffle.png"),
        "autoplay": ("btn_autoplay", "btn_autoplay.png"),
        "queue": ("btn_queue", "btn_queue.png"),
        "logs": ("btn_logs", "btn_logs.png"),
        "vol": ("ico_vol", "ico_vol.png"),
        "mute": ("ico_mute", "ico_mute.png"),
        "dsp": ("ico_dsp", "ico_dsp.png"),
        "user": ("ico_user", "ico_user.png"),
        "lyrics": ("ico_lyrics", "ico_lyrics.png"),
        "cpu": ("ico_cpu", "ico_cpu.png"),
        "ram": ("ico_ram", "ico_ram.png"),
        "net": ("ico_net", "ico_net.png"),
        "clock": ("ico_clock", "ico_clock.png"),
        "trash": ("ico_trash", "ico_trash.png"),
        "fire": ("ico_fire", "ico_fire.png"),
        "pg_prev": ("ico_pg_prev", "ico_pg_prev.png"),
        "pg_next": ("ico_pg_next", "ico_pg_next.png"),
    }


async def _dynamic_prefix(bot, message: discord.Message):
    if not ENABLE_PREFIX_COMMANDS:
        return commands.when_mentioned(bot, message)
    pfx = bot.brand.prefix
    if BOT_MODE == "public" and message.guild:
        gs = await db.get_guild_settings(message.guild.id)
        if gs.get("prefix"):
            pfx = gs["prefix"]
    cand = [f"{pfx} ", pfx, f"{pfx.upper()} ", pfx.upper(), f"{pfx.lower()} ", pfx.lower()]
    content = getattr(message, "content", "") or ""
    if pfx and len(content) >= len(pfx) and content[:len(pfx)].lower() == pfx.lower():
        actual = content[:len(pfx)]
        cand = [f"{actual} ", actual] + cand
    prefixes = list(dict.fromkeys(cand))
    return commands.when_mentioned_or(*prefixes)(bot, message)


class SoundDeckBot(_BASE_BOT_CLS):
    def __init__(self, brand: BotBrandConfig, fleet_registry: dict):
        self.brand = brand
        self.fleet_registry = fleet_registry
        intents = discord.Intents.default()
        intents.message_content = ENABLE_PREFIX_COMMANDS
        intents.voice_states = True
        intents.guilds = True
        intents.guild_messages = ENABLE_PREFIX_COMMANDS

        kwargs = {
            "command_prefix": _dynamic_prefix,
            "intents": intents,
            "help_command": None,
            "case_insensitive": True,
            "description": f"{brand.name} • {brand.footer}",
        }
        if BOT_MODE == "public":
            kwargs["chunk_guilds_at_startup"] = False
        super().__init__(**kwargs)

        self._players = {}
        self._custom_theme_emojis: dict[str, dict[str, str]] = {}
        self.session: aiohttp.ClientSession | None = None
        self._warmer_task: asyncio.Task | None = None
        self._asset_refresh_task: asyncio.Task | None = None
        self._local_banner_path = os.path.join(_ASSETS_DIR, f"eq-{brand.asset_theme}.gif")
        self._local_paused_path = os.path.join(_ASSETS_DIR, f"paused-{brand.asset_theme}.png")

    @property
    def fleet(self):
        return list(self.fleet_registry.values())

    async def ensure_guild_theme_emojis(self, hex_color: str) -> dict[str, str]:
        hex_u = hex_color.strip().lstrip("#").upper()
        if len(hex_u) != 6:
            return {}
        if hex_u in self._custom_theme_emojis and len(self._custom_theme_emojis[hex_u]) == 3:
            return self._custom_theme_emojis[hex_u]
        if len(self._custom_theme_emojis) >= MAX_CUSTOM_THEMES:
            return {}
        guilds_dir = os.path.join(_ASSETS_DIR, "guilds")
        try:
            paths = await asyncio.get_running_loop().run_in_executor(None, generate_color_pack, hex_u, guilds_dir)
        except Exception:
            return {}
        names = {"eq_live": f"eq_{hex_u.lower()}", "knob": f"knob_{hex_u.lower()}", "loading": f"load_{hex_u.lower()}"}
        try:
            existing = {e.name: e for e in await self.fetch_application_emojis()}
        except Exception:
            return {}
        res: dict[str, str] = {}
        slots_used = len(existing)
        for key, ename in names.items():
            if ename in existing:
                res[key] = str(existing[ename])
                continue
            if slots_used >= 1900:
                continue
            fp = paths.get(key, "")
            if os.path.isfile(fp):
                try:
                    raw = open(fp, "rb").read()
                    created = await self.create_application_emoji(name=ename, image=raw)
                    res[key] = str(created)
                    slots_used += 1
                    await asyncio.sleep(0.35)
                except Exception:
                    pass
        if res:
            self._custom_theme_emojis[hex_u] = res
        return res

    async def apply_bot_theme(self, hex_color: str) -> None:
        """Replace this bot's global theme color, banner PNG/GIF, and 3 emojis IN PLACE (stays 30 total!)."""
        hex_u = hex_color.strip().lstrip("#").upper()
        if len(hex_u) != 6:
            return
        self.brand.color = discord.Color(int(hex_u, 16))
        theme = self.brand.asset_theme
        import shutil
        gdir = os.path.join(_ASSETS_DIR, "guilds")
        paths = await asyncio.get_running_loop().run_in_executor(None, generate_color_pack, hex_u, gdir)
        os.makedirs(os.path.join(_ASSETS_DIR, "emojis"), exist_ok=True)
        for src_k, dst_rel in (
            ("banner", f"eq-{theme}.gif"),
            ("paused", f"paused-{theme}.png"),
            ("eq_live", os.path.join("emojis", f"eq_{theme}.gif")),
            ("knob", os.path.join("emojis", f"knob_{theme}.png")),
            ("loading", os.path.join("emojis", f"load_{theme}.gif")),
        ):
            if os.path.isfile(paths.get(src_k, "")):
                shutil.copyfile(paths[src_k], os.path.join(_ASSETS_DIR, dst_rel))
        names = {"eq_live": f"eq_{theme}", "knob": f"knob_{theme}", "loading": f"load_{theme}"}
        try:
            existing = {e.name: e for e in await self.fetch_application_emojis()}
            for key, ename in names.items():
                fp = paths.get(key, "")
                if not os.path.isfile(fp):
                    continue
                if ename in existing:
                    try:
                        await existing[ename].delete()
                    except Exception:
                        pass
                with open(fp, "rb") as f:
                    created = await self.create_application_emoji(name=ename, image=f.read())
                self.brand._emojis[key] = str(created)
                await asyncio.sleep(0.35)
        except Exception as exc:
            print(f"[Bot #{self.brand.slot}] Theme emoji update warning: {exc}", flush=True)

    async def _http_socket_warmer(self):
        try:
            await asyncio.sleep(5 + self.brand.slot * 3)
            while not self.is_closed():
                try:
                    hs = getattr(self.http, "_HTTPClient__session", None)
                    if hs and not hs.closed:
                        async with hs.get("https://discord.com/api/v10/gateway", timeout=aiohttp.ClientTimeout(total=4.0)) as r:
                            await r.read()
                except Exception:
                    pass
                await asyncio.sleep(25)
        except asyncio.CancelledError:
            pass

    async def _auto_sync_application_emojis(self):
        """Zero-CDN auto-upload from local ./assets/emojis/ (with SHA-256 update sync) or ASSET_BASE_URL."""
        await self.wait_until_ready()
        base_url = os.environ.get("ASSET_BASE_URL", "").strip().rstrip("/")
        theme = self.brand.asset_theme
        local_dir = os.path.join(_ASSETS_DIR, "emojis")
        if not base_url:
            try:
                self.brand._emojis = await sync_application_emojis(
                    self, assets_dir=_ASSETS_DIR, theme=theme, slot=self.brand.slot, existing_overrides=self.brand._emojis
                )
                print(f"[Bot #{self.brand.slot} | {self.brand.name}] Icons active via cv2-audio-deck: {len(self.brand._emojis)}", flush=True)
            except Exception as exc:
                print(f"[Bot #{self.brand.slot}] Emoji sync warning: {exc}", flush=True)
            return
        manifest_path = os.path.join(_ASSETS_DIR, "emoji_manifest.json")
        state_path = os.path.join(_ASSETS_DIR, f".emoji_synced_{self.brand.slot}.json")

        local_hashes = {}
        if os.path.isfile(manifest_path):
            try:
                mdata = json.load(open(manifest_path, "r", encoding="utf-8"))
                local_hashes = (mdata.get(theme) or {}).get("files", {})
            except Exception:
                pass
        prev_hashes = {}
        if os.path.isfile(state_path):
            try:
                prev_hashes = json.load(open(state_path, "r", encoding="utf-8"))
            except Exception:
                pass

        try:
            existing = {e.name: e for e in await self.fetch_application_emojis()}
        except Exception as exc:
            print(f"[Bot #{self.brand.slot}] Emoji fetch warning: {exc}", flush=True)
            return

        new_hashes = dict(prev_hashes)
        uploaded = 0
        manifest = _emoji_manifest(theme)

        for key, (ename, fname) in manifest.items():
            if self.brand._emojis.get(key):
                continue
            cur_hash = local_hashes.get(fname, "")
            hash_changed = bool(cur_hash and prev_hashes.get(fname) and prev_hashes.get(fname) != cur_hash)
            if ename in existing and not hash_changed:
                self.brand._emojis[key] = str(existing[ename])
                if cur_hash:
                    new_hashes[fname] = cur_hash
                continue

            raw = None
            local_file = os.path.join(local_dir, fname)
            if os.path.isfile(local_file):
                try:
                    raw = open(local_file, "rb").read()
                except OSError:
                    raw = None
            elif base_url and self.session:
                try:
                    async with self.session.get(f"{base_url}/emojis/{fname}", timeout=aiohttp.ClientTimeout(total=8)) as r:
                        if r.status == 200:
                            raw = await r.read()
                except Exception:
                    pass
            if not raw:
                if ename in existing:
                    self.brand._emojis[key] = str(existing[ename])
                continue

            try:
                if ename in existing and hash_changed:
                    await existing[ename].delete()
                created = await self.create_application_emoji(name=ename, image=raw)
                self.brand._emojis[key] = str(created)
                if cur_hash:
                    new_hashes[fname] = cur_hash
                uploaded += 1
                await asyncio.sleep(0.35)
            except Exception as exc:
                print(f"[Bot #{self.brand.slot}] Emoji upload skip ({ename}): {exc}", flush=True)

        if new_hashes:
            try:
                os.makedirs(_ASSETS_DIR, exist_ok=True)
                json.dump(new_hashes, open(state_path, "w", encoding="utf-8"))
            except Exception:
                pass
        print(f"[Bot #{self.brand.slot} | {self.brand.name}] Icons active: {len(self.brand._emojis)}/{len(manifest)} (uploaded {uploaded}).", flush=True)

    async def _banner_channel_refresher(self):
        """Optional Zero-CDN banner CDN cache via ASSET_CHANNEL_ID (refreshes signed URL every 12h)."""
        chan_id = os.environ.get("ASSET_CHANNEL_ID", "").strip()
        if not chan_id.isdigit() or self.brand.banner_url:
            return
        await self.wait_until_ready()
        channel = self.get_channel(int(chan_id))
        if channel is None:
            return
        try:
            while not self.is_closed():
                files = []
                if os.path.isfile(self._local_banner_path):
                    files.append(discord.File(self._local_banner_path, filename=f"eq-{self.brand.asset_theme}.gif"))
                if os.path.isfile(self._local_paused_path):
                    files.append(discord.File(self._local_paused_path, filename=f"paused-{self.brand.asset_theme}.png"))
                if files:
                    msg = await channel.send(files=files)
                    for att in msg.attachments:
                        if att.filename.startswith("eq-"):
                            self.brand.banner_url = att.url
                        elif att.filename.startswith("paused-"):
                            self.brand.paused_banner_url = att.url
                await asyncio.sleep(43200)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            print(f"[Bot #{self.brand.slot}] Banner channel sync warning: {exc}", flush=True)

    async def setup_hook(self):
        self.session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(),
            timeout=aiohttp.ClientTimeout(total=8.0),
            headers={"User-Agent": "Mozilla/5.0 (compatible; SoundDeck/1.0)"},
        )
        self._warmer_task = asyncio.create_task(self._http_socket_warmer())
        gs0 = await db.get_guild_settings(0)
        if gs0.get("accent_color"):
            hx = gs0["accent_color"].lstrip("#")
            if len(hx) == 6:
                self.brand.color = discord.Color(int(hx, 16))
        asyncio.create_task(self._auto_sync_application_emojis())
        self._asset_refresh_task = asyncio.create_task(self._banner_channel_refresher())

        if AUDIO_BACKEND == "lavalink" and wavelink is not None and self.brand.slot == 1:
            nodes_json = os.environ.get("LAVALINK_NODES", "").strip()
            nodes = []
            if nodes_json:
                try:
                    for item in json.loads(nodes_json):
                        if isinstance(item, dict) and item.get("uri") and item.get("password"):
                            nodes.append(wavelink.Node(uri=item["uri"].strip(), password=item["password"].strip()))
                except Exception as exc:
                    print(f"[lavalink] LAVALINK_NODES parse warning: {exc}", flush=True)
            if not nodes:
                uri = os.environ.get("LAVALINK_URI", "http://lavalink:2333").strip()
                pw = os.environ.get("LAVALINK_PASSWORD", "change_me_strong_password").strip()
                if pw == "change_me_strong_password":
                    print("[SECURITY] WARNING: LAVALINK_PASSWORD is still default! Change it in .env.", flush=True)
                nodes = [wavelink.Node(uri=uri, password=pw)]
            try:
                await wavelink.Pool.connect(nodes=nodes, client=self, cache_capacity=200)
                print(f"[lavalink] Connected {len(nodes)} node(s)", flush=True)
            except Exception as exc:
                print(f"[lavalink] Connection warning: {exc}", flush=True)

        cog_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cogs")
        for fp in sorted(glob.glob(os.path.join(cog_dir, "*.py"))):
            fn = os.path.basename(fp)
            if fn.startswith("_"):
                continue
            cname = f"cogs.{os.path.splitext(fn)[0]}"
            try:
                if inspect.iscoroutinefunction(self.load_extension):
                    await self.load_extension(cname)
                else:
                    self.load_extension(cname)
                print(f"[Bot #{self.brand.slot} | {self.brand.name}] Loaded cog: {cname}", flush=True)
            except Exception as exc:
                print(f"[Bot #{self.brand.slot}] Failed to load {cname}: {exc}", file=sys.stderr, flush=True)

        if self.brand.slot not in _SYNCED_SLOTS:
            _SYNCED_SLOTS.add(self.brand.slot)
            asyncio.create_task(self._background_sync())

    async def _background_sync(self):
        await self.wait_until_ready()
        try:
            if BOT_MODE == "single" and self.brand.guild_id.isdigit():
                guild = discord.Object(id=int(self.brand.guild_id))
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
            else:
                synced = await self.tree.sync()
            print(f"[Bot #{self.brand.slot} | {self.brand.name}] Synced {len(synced)} command(s) (mode={BOT_MODE}, backend={AUDIO_BACKEND}).", flush=True)
        except Exception as exc:
            print(f"[Bot #{self.brand.slot}] Sync warning: {exc}", file=sys.stderr, flush=True)

    async def on_ready(self):
        print(f"[ready] Bot #{self.brand.slot} ({self.brand.name}) as {self.user} | {len(self.guilds)} guild(s) | mode={BOT_MODE}", flush=True)
        print("Server marked as running... Done!", flush=True)
        if ALLOWED_GUILD_IDS:
            for g in list(self.guilds):
                if g.id not in ALLOWED_GUILD_IDS:
                    print(f"[guard] Leaving non-whitelisted guild {g.id} on startup.", flush=True)
                    try:
                        await g.leave()
                    except Exception:
                        pass
        try:
            await self.change_presence(activity=discord.Streaming(name=self.brand.idle_status, url=self.brand.stream_url))
        except Exception:
            pass

    async def on_guild_join(self, guild: discord.Guild):
        if BOT_MODE in ("single", "fleet") and self.brand.guild_id.isdigit() and guild.id != int(self.brand.guild_id):
            print(f"[guard] Leaving unauthorized guild {guild.id} (locked to {self.brand.guild_id}).", flush=True)
            try:
                await guild.leave()
            except Exception:
                pass
        elif ALLOWED_GUILD_IDS and guild.id not in ALLOWED_GUILD_IDS:
            print(f"[guard] Leaving non-whitelisted guild {guild.id} (ALLOWED_GUILD_IDS active).", flush=True)
            try:
                await guild.leave()
            except Exception:
                pass

    async def on_guild_remove(self, guild: discord.Guild):
        player = self._players.pop(guild.id, None)
        if player:
            try:
                await player.stop()
            except Exception:
                pass

    async def on_wavelink_track_end(self, payload):
        reason = str(getattr(payload, "reason", "") or "").lower()
        if reason == "replaced":
            return
        if payload.player and payload.player.guild:
            p = self._players.get(payload.player.guild.id)
            if p:
                if getattr(p, "_suppress_after", False):
                    p._suppress_after = False
                    return
                await p._on_track_end(load_failed=(reason in ("loadfailed", "cleanup")))

    async def on_command(self, ctx: commands.Context):
        if ctx.interaction is None and ctx.message is not None:
            try:
                await ctx.message.delete(delay=2.5)
            except Exception:
                pass

    async def on_command_error(self, ctx: commands.Context, error: Exception):
        if isinstance(error, commands.CommandNotFound):
            return
        msg = (
            "This command can only be used inside a server."
            if isinstance(error, commands.NoPrivateMessage)
            else (
                f"Missing argument: `{error.param.name}`."
                if isinstance(error, commands.MissingRequiredArgument)
                else ("Invalid argument provided." if isinstance(error, commands.BadArgument) else "An unexpected error occurred.")
            )
        )
        if not isinstance(error, (commands.NoPrivateMessage, commands.MissingRequiredArgument, commands.BadArgument)):
            print(f"[Bot #{self.brand.slot} error] '{ctx.command}': {error}", file=sys.stderr, flush=True)
        layout = ui.LayoutView(timeout=None)
        layout.add_item(ui.Container(
            ui.TextDisplay(f"### {self.brand.symbol} STUDIO ALERT"),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
            ui.TextDisplay(msg),
            ui.TextDisplay(f"-# {self.brand.footer}"),
            accent_colour=self.brand.error_color,
        ))
        try:
            if ctx.interaction is not None:
                if ctx.interaction.response.is_done():
                    await ctx.interaction.followup.send(view=layout, ephemeral=True)
                else:
                    await ctx.send(view=layout, ephemeral=True)
            else:
                await ctx.send(view=layout, delete_after=4)
        except discord.HTTPException:
            pass

    async def close(self):
        for tk in (self._warmer_task, self._asset_refresh_task):
            if tk and not tk.done():
                tk.cancel()
        for player in list(getattr(self, "_players", {}).values()):
            try:
                await player.disconnect()
            except Exception:
                pass
        if self.session and not self.session.closed:
            try:
                await self.session.close()
            except Exception:
                pass
        await super().close()


async def supervise_bot(cfg: BotBrandConfig, fleet_registry: dict):
    backoff = 5
    while True:
        await _wait_for_internet()
        bot = SoundDeckBot(cfg, fleet_registry)
        fleet_registry[cfg.slot] = bot
        start_ts = time.time()
        try:
            await bot.start(cfg.token, reconnect=True)
        except discord.LoginFailure as exc:
            print(f"[CRITICAL] Bot #{cfg.slot} invalid token: {exc}", file=sys.stderr, flush=True)
            fleet_registry.pop(cfg.slot, None)
            return
        except Exception as exc:
            print(f"[watchdog] Bot #{cfg.slot} disconnected ({exc}). Reconnecting in {backoff}s...", file=sys.stderr, flush=True)
        finally:
            if not bot.is_closed():
                try:
                    await asyncio.wait_for(bot.close(), timeout=5.0)
                except Exception:
                    pass
        backoff = 5 if (time.time() - start_ts > 60) else min(backoff * 2, 30)
        await asyncio.sleep(backoff)


async def launch_fleet():
    await db.init()
    if AUDIO_BACKEND == "native":
        try:
            print(f"[startup] FFmpeg ready: {get_ffmpeg_executable()}", flush=True)
        except RuntimeError as exc:
            print(f"[startup] WARNING: {exc}", file=sys.stderr, flush=True)
    max_slots = 1 if BOT_MODE in ("single", "public") else 10
    configs = [BotBrandConfig(s) for s in range(1, max_slots + 1) if BotBrandConfig(s).token]
    if not configs:
        print("ERROR: No BOT_1_TOKEN found in .env. Run 'python setup.py' first.", file=sys.stderr, flush=True)
        sys.exit(1)
    print(f"[startup] Launching SoundDeck v1.2.11 | mode={BOT_MODE} | backend={AUDIO_BACKEND} | bots={len(configs)}", flush=True)
    registry: dict[int, SoundDeckBot] = {}
    try:
        await asyncio.gather(*(supervise_bot(c, registry) for c in configs))
    finally:
        from utils.audio_source import close_radio_session
        for fn in (close_radio_session, close_sessions):
            try:
                await fn()
            except Exception:
                pass
        await db.close()


def main():
    try:
        asyncio.run(launch_fleet())
    except KeyboardInterrupt:
        print("\n[shutdown] SoundDeck stopped cleanly.", flush=True)


if __name__ == "__main__":
    main()
