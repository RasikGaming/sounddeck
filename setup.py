"""SoundDeck interactive first-run setup wizard (python setup.py)."""
import re
import sys
import shutil
import secrets
import subprocess


def ask(prompt: str, default: str = "") -> str:
    val = input(f"{prompt}{' [' + default + ']' if default else ''}: ").strip()
    return val or default


def main():
    print("\n=== SoundDeck v1.0.0 - Setup Wizard ===\n")
    mode = ask("Deployment mode (single / fleet / public)", "single").lower()
    if mode not in ("single", "fleet", "public"):
        sys.exit("Invalid mode.")
    backend = ask("Audio backend (native / lavalink)", "lavalink" if mode == "public" else "native").lower()
    if backend not in ("native", "lavalink"):
        sys.exit("Invalid backend.")
    token = ask("Discord Bot Token (BOT_1_TOKEN)", "")
    guild_id = ask("Guild ID (required for single/fleet)", "")
    name = ask("Bot Display Name", "SOUNDDECK")
    color = ask("Accent Hex Color", "#00E5FF")
    hex_clean = (color.lstrip("#") if re.match(r"^#?[0-9a-fA-F]{6}$", color) else "00E5FF").upper()
    theme = re.sub(r"[^a-z0-9_]+", "", name.lower())[:16] or "sounddeck"
    sp_id = ask("Spotify Client ID (optional)", "")
    sp_sec = ask("Spotify Client Secret (optional)", "") if sp_id else ""
    ll_pass = secrets.token_urlsafe(18) if backend == "lavalink" else "change_me_strong_password"

    lines = [
        f"BOT_MODE={mode}", f"AUDIO_BACKEND={backend}", "DATABASE_URL=",
        "PREFIX=p", f"ENABLE_PREFIX_COMMANDS={'false' if mode == 'public' else 'true'}",
        "MAX_QUEUE_SIZE=100", "IDLE_TIMEOUT=180",
        f"DEFAULT_THEME_COLOR=#{hex_clean}", f"DEFAULT_THEME_NAME={theme}",
        "TIMEZONE=UTC", "LOCALE=en", "BOT_OWNER_IDS=",
        "ASSET_BASE_URL=", "ASSET_CHANNEL_ID=",
        f"SPOTIFY_CLIENT_ID={sp_id}", f"SPOTIFY_CLIENT_SECRET={sp_sec}",
        "LAVALINK_URI=http://lavalink:2333", f"LAVALINK_PASSWORD={ll_pass}", "LAVALINK_SECURE=false", "",
        f"BOT_1_TOKEN={token}", f"BOT_1_GUILD_ID={guild_id}", "BOT_1_PREFIX=p",
        f"BOT_1_NAME={name}", f"BOT_1_FOOTER={name} - Studio Sound 48kHz",
        f"BOT_1_IDLE_STATUS=Studio Sound - {name}", "BOT_1_STREAM_URL=https://www.twitch.tv/discord",
        f"BOT_1_COLOR=0x{hex_clean}", "BOT_1_ERROR_COLOR=0xE74C3C", "BOT_1_SYMBOL=✦",
        "BOT_1_PIPELINE=48kHz Stereo Opus", f"BOT_1_ASSET_THEME={theme}",
        "BOT_1_BAR_FILL=━", "BOT_1_BAR_KNOB=🔘", "BOT_1_BAR_EMPTY=─",
        "BOT_1_BANNER_URL=", "BOT_1_PAUSED_BANNER_URL=",
    ]
    with open(".env", "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\nWrote .env cleanly.")
    try:
        subprocess.run([sys.executable, "scripts/generate_assets.py", "--color", f"#{hex_clean}", "--theme", theme], check=True)
    except Exception as exc:
        print(f"Asset gen skipped ({exc}). Install Pillow to generate custom icons.")
    print(f"ffmpeg: {shutil.which('ffmpeg') or 'MISSING'} | deno: {shutil.which('deno') or 'auto-downloaded'}")
    print("Next:", "docker compose --profile lavalink up -d --build" if backend == "lavalink" else "python main.py")


if __name__ == "__main__":
    main()
