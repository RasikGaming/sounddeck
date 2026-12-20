"""Control-access guards & playlist import parser for SoundDeck."""
import json
import re
from utils.database import db


def check_member_control_access(
    member,
    bot_channel,
    current_track,
    dj_role_id: int = 0,
    allow_requester: bool = True,
) -> tuple[bool, str]:
    """Return (allowed, error_reason) for mutating playback/queue actions."""
    if member is None:
        return True, ""
    perms = getattr(member, "guild_permissions", None)
    if perms and (perms.administrator or perms.manage_guild):
        return True, ""

    user_vc = getattr(getattr(member, "voice", None), "channel", None)
    if bot_channel is not None and (user_vc is None or user_vc.id != bot_channel.id):
        return False, "Join the same voice channel as the bot to use playback controls."

    if allow_requester and current_track is not None:
        req = getattr(current_track, "requester", None)
        if req is not None and getattr(req, "id", None) == getattr(member, "id", -1):
            return True, ""

    if dj_role_id:
        role_ids = {r.id for r in (getattr(member, "roles", None) or [])}
        if dj_role_id in role_ids:
            return True, ""
        # Allow if member is listening alone with the bot
        if bot_channel is not None:
            humans = [m for m in bot_channel.members if not getattr(m, "bot", False)]
            if len(humans) <= 1:
                return True, ""
        return False, f"This action requires the <@&{dj_role_id}> DJ role (or Manage Server)."

    return True, ""


async def check_control_access(guild_id: int, member, player, *, allow_requester: bool = True) -> tuple[bool, str]:
    """Async wrapper fetching RAM-cached guild_settings for DJ & VC enforcement."""
    gs = await db.get_guild_settings(guild_id)
    vc = player._get_voice_client() if player else None
    bot_chan = getattr(vc, "channel", None) if vc else None
    cur = getattr(player, "current", None) if player else None
    return check_member_control_access(
        member, bot_chan, cur, dj_role_id=int(gs.get("dj_role_id") or 0), allow_requester=allow_requester
    )


def parse_import_payload(filename: str, raw_bytes: bytes, max_tracks: int = 100) -> list[dict]:
    """Parse SoundDeck JSON exports, M3U8 playlists, or newline-separated track/URL text files."""
    text = raw_bytes.decode("utf-8", errors="ignore").strip()
    if not text:
        return []
    low_name = (filename or "").lower()
    items: list[dict] = []

    if low_name.endswith(".json") or text.startswith("{") or text.startswith("["):
        data = json.loads(text)
        raw_list = data.get("tracks", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for row in raw_list[:max_tracks]:
            if isinstance(row, dict) and (row.get("url") or row.get("title")):
                items.append({
                    "title": str(row.get("title") or "").strip(),
                    "artist": str(row.get("artist") or "Unknown Artist").strip(),
                    "url": str(row.get("url") or "").strip(),
                    "duration": float(row.get("duration") or 0),
                })
        return items

    # M3U8 / plain-text lines
    pending_title, pending_artist, pending_dur = "", "", 0.0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF:"):
            m = re.match(r"#EXTINF:(-?\d+(?:\.\d+)?)\s*,(.*)", line)
            if m:
                pending_dur = max(0.0, float(m.group(1)))
                meta = m.group(2).strip()
                if " - " in meta:
                    pending_artist, pending_title = [p.strip() for p in meta.split(" - ", 1)]
                else:
                    pending_title, pending_artist = meta, "Unknown Artist"
            continue
        if line.startswith("#"):
            continue
        if line.startswith(("http://", "https://")):
            items.append({
                "title": pending_title or line,
                "artist": pending_artist or "Unknown Artist",
                "url": line,
                "duration": pending_dur,
            })
        else:
            if " - " in line:
                a, t = [p.strip() for p in line.split(" - ", 1)]
                items.append({"title": t, "artist": a, "url": "", "duration": 0.0})
            else:
                items.append({"title": line, "artist": "Unknown Artist", "url": "", "duration": 0.0})
        pending_title, pending_artist, pending_dur = "", "", 0.0
        if len(items) >= max_tracks:
            break
    return items
