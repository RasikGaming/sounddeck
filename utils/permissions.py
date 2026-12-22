"""Control-access guards, SSRF URL filter, cooldowns & playlist import parser for SoundDeck."""
import ipaddress
import json
import re
import time
import urllib.parse

from utils.database import db

_COOLDOWNS: dict[tuple[str, int], float] = {}
_BLOCKED_HOSTS = {"localhost", "metadata.google.internal", "metadata.goog"}
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")


def is_safe_public_url(raw: str) -> tuple[bool, str]:
    """Block SSRF URLs (non-http(s) schemes, localhost, IMDS 169.254.169.254, private/Tailscale IPs)."""
    text = (raw or "").strip()
    if not text:
        return False, "Empty query."
    # Allow plain-text search queries and spotify: URIs
    if "://" not in text:
        return True, ""
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme.lower() not in ("http", "https"):
        return False, "Only http:// and https:// links are allowed."
    host = (parsed.hostname or "").strip().lower()
    if not host or host in _BLOCKED_HOSTS or host.endswith((".local", ".internal")):
        return False, "Internal or local addresses are blocked."
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return False, "Private or loopback IP links are blocked."
        if ip.version == 4 and ip in _CGNAT_NET:
            return False, "Private tunnel IP links are blocked."
    except ValueError:
        pass
    return True, ""


def check_cooldown(bucket: str, entity_id: int, seconds: float) -> tuple[bool, float]:
    """Sliding in-memory cooldown returning (allowed, retry_after_seconds)."""
    now = time.monotonic()
    if len(_COOLDOWNS) > 2000:
        stale = [k for k, exp in _COOLDOWNS.items() if now >= exp]
        for k in stale:
            _COOLDOWNS.pop(k, None)
    key = (bucket, int(entity_id))
    exp = _COOLDOWNS.get(key, 0.0)
    if now < exp:
        return False, round(exp - now, 1)
    _COOLDOWNS[key] = now + float(seconds)
    return True, 0.0


def check_member_control_access(
    member,
    bot_channel,
    current_track,
    dj_role_id: int = 0,
    allow_requester: bool = True,
) -> tuple[bool, str]:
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
        if bot_channel is not None:
            humans = [m for m in bot_channel.members if not getattr(m, "bot", False)]
            if len(humans) <= 1:
                return True, ""
        return False, f"This action requires the <@&{dj_role_id}> DJ role (or Manage Server)."
    return True, ""


async def check_control_access(guild_id: int, member, player, *, allow_requester: bool = True) -> tuple[bool, str]:
    gs = await db.get_guild_settings(guild_id)
    vc = player._get_voice_client() if player else None
    bot_chan = getattr(vc, "channel", None) if vc else None
    cur = getattr(player, "current", None) if player else None
    return check_member_control_access(
        member, bot_chan, cur, dj_role_id=int(gs.get("dj_role_id") or 0), allow_requester=allow_requester
    )


def parse_import_payload(filename: str, raw_bytes: bytes, max_tracks: int = 100) -> list[dict]:
    text = raw_bytes.decode("utf-8", errors="ignore").strip()
    if not text:
        return []
    low_name = (filename or "").lower()
    items: list[dict] = []
    if low_name.endswith(".json") or text.startswith(("{", "[")):
        data = json.loads(text)
        raw_list = data.get("tracks", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for row in raw_list[:max_tracks]:
            if isinstance(row, dict) and (row.get("url") or row.get("title")):
                u = str(row.get("url") or "").strip()
                if u and not is_safe_public_url(u)[0]:
                    continue
                items.append({
                    "title": str(row.get("title") or "").strip(),
                    "artist": str(row.get("artist") or "Unknown Artist").strip(),
                    "url": u,
                    "duration": float(row.get("duration") or 0),
                })
        return items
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
        if "://" in line:
            if not is_safe_public_url(line)[0]:
                pending_title, pending_artist, pending_dur = "", "", 0.0
                continue
            items.append({"title": pending_title or line, "artist": pending_artist or "Unknown Artist", "url": line, "duration": pending_dur})
        elif " - " in line:
            a, t = [p.strip() for p in line.split(" - ", 1)]
            items.append({"title": t, "artist": a, "url": "", "duration": 0.0})
        else:
            items.append({"title": line, "artist": "Unknown Artist", "url": "", "duration": 0.0})
        pending_title, pending_artist, pending_dur = "", "", 0.0
        if len(items) >= max_tracks:
            break
    return items
