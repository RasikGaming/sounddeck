"""
Pluggable Async Persistence Engine (utils/database.py)

- Default: Serialized SQLite WAL worker (auto TRUNCATE checkpoint every 25 writes, 5MB x 3 log rotation)
- Optional: PostgreSQL via asyncpg when DATABASE_URL=postgresql://... is configured
- Tables: likes, play_logs, guild_settings (RAM-cached per-guild config for public mode)
"""

import os
import time
import sqlite3
import asyncio
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor

try:
    import asyncpg
except ImportError:
    asyncpg = None

_RAW_DSN = os.environ.get("DATABASE_URL", "").strip()
_USE_PG = _RAW_DSN.startswith(("postgresql://", "postgres://"))
_DEFAULT_SQLITE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "likes.db")
if _RAW_DSN.startswith("sqlite:///"):
    DB_PATH = _RAW_DSN.removeprefix("sqlite:///")
else:
    DB_PATH = _DEFAULT_SQLITE

LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "logs")
_MAX_LOG_BYTES = 5 * 1024 * 1024
_LOG_BACKUPS = 3
_CHECKPOINT_EVERY = 25

DEFAULT_GUILD_SETTINGS = {
    "accent_color": "",
    "prefix": "",
    "default_volume": 100,
    "default_dsp": "studio",
    "idle_timeout": int(os.environ.get("IDLE_TIMEOUT", 180)),
    "always_on_247": False,
    "sponsorblock": True,
    "dj_role_id": 0,
    "request_channel_id": 0,
}


def _rotate_log_if_needed(log_file: str):
    try:
        if not os.path.isfile(log_file) or os.path.getsize(log_file) < _MAX_LOG_BYTES:
            return
        for idx in range(_LOG_BACKUPS - 1, 0, -1):
            src, dst = f"{log_file}.{idx}", f"{log_file}.{idx + 1}"
            if os.path.isfile(src):
                os.replace(src, dst)
        os.replace(log_file, f"{log_file}.1")
    except OSError:
        pass


class AsyncStudioDB:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="StudioDB")
        self._conn: sqlite3.Connection | None = None
        self._pg_pool = None
        self._initialized = False
        self._writes_since_ckpt = 0
        self._settings_cache: dict[int, dict] = {}

    @property
    def is_postgres(self) -> bool:
        return bool(self._pg_pool is not None)

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=10000")
            self._conn.execute("PRAGMA wal_autocheckpoint=200")
            self._conn.execute("PRAGMA cache_size=-16000")
            self._conn.execute("PRAGMA temp_store=MEMORY")
        return self._conn

    def _maybe_checkpoint(self, conn: sqlite3.Connection, force: bool = False):
        self._writes_since_ckpt += 1
        if force or self._writes_since_ckpt >= _CHECKPOINT_EVERY:
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                self._writes_since_ckpt = 0
            except Exception:
                pass

    async def _run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._executor, fn, *args)

    async def init(self):
        if self._initialized:
            return
        if _USE_PG and asyncpg is not None:
            self._pg_pool = await asyncpg.create_pool(dsn=_RAW_DSN, min_size=1, max_size=8)
            async with self._pg_pool.acquire() as c:
                await c.execute(
                    "CREATE TABLE IF NOT EXISTS likes ("
                    "user_id BIGINT, url TEXT, title TEXT, artist TEXT, duration DOUBLE PRECISION DEFAULT 0, "
                    "thumbnail TEXT DEFAULT '', provider TEXT DEFAULT 'YouTube', "
                    "liked_at BIGINT DEFAULT EXTRACT(EPOCH FROM NOW())::BIGINT, PRIMARY KEY (user_id, url))"
                )
                await c.execute(
                    "CREATE TABLE IF NOT EXISTS play_logs ("
                    "id BIGSERIAL PRIMARY KEY, guild_id BIGINT, user_id BIGINT, user_name TEXT, "
                    "title TEXT, artist TEXT, url TEXT, duration DOUBLE PRECISION DEFAULT 0, played_at BIGINT)"
                )
                await c.execute(
                    "CREATE TABLE IF NOT EXISTS guild_settings ("
                    "guild_id BIGINT PRIMARY KEY, accent_color TEXT DEFAULT '', prefix TEXT DEFAULT '', "
                    "default_volume INT DEFAULT 100, default_dsp TEXT DEFAULT 'studio', idle_timeout INT DEFAULT 180, "
                    "always_on_247 INT DEFAULT 0, sponsorblock INT DEFAULT 1, dj_role_id BIGINT DEFAULT 0, request_channel_id BIGINT DEFAULT 0)"
                )
            self._initialized = True
            return
        await self._run(self._init_sqlite)

    def _init_sqlite(self):
        conn = self._get_conn()
        conn.execute(
            "CREATE TABLE IF NOT EXISTS likes ("
            "user_id INTEGER, url TEXT, title TEXT, artist TEXT, duration REAL DEFAULT 0, "
            "thumbnail TEXT DEFAULT '', provider TEXT DEFAULT 'YouTube', liked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
            "PRIMARY KEY (user_id, url))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS play_logs ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, user_id INTEGER, user_name TEXT, "
            "title TEXT, artist TEXT, url TEXT, duration REAL DEFAULT 0, played_at INTEGER)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS guild_settings ("
            "guild_id INTEGER PRIMARY KEY, accent_color TEXT DEFAULT '', prefix TEXT DEFAULT '', "
            "default_volume INTEGER DEFAULT 100, default_dsp TEXT DEFAULT 'studio', idle_timeout INTEGER DEFAULT 180, "
            "always_on_247 INTEGER DEFAULT 0, sponsorblock INTEGER DEFAULT 1, dj_role_id INTEGER DEFAULT 0, request_channel_id INTEGER DEFAULT 0)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_likes_user_time ON likes (user_id, liked_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_likes_url ON likes (url)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_logs_guild_user ON play_logs (guild_id, user_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_logs_guild_time ON play_logs (guild_id, played_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_logs_guild_track ON play_logs (guild_id, title, artist)")
        conn.commit()
        self._maybe_checkpoint(conn, force=True)
        self._initialized = True

    # ── Guild Settings (RAM-Cached) ───────────────────────────────────

    async def get_guild_settings(self, guild_id: int) -> dict:
        if guild_id in self._settings_cache:
            return dict(self._settings_cache[guild_id])
        if not self._initialized:
            await self.init()
        if self._pg_pool:
            async with self._pg_pool.acquire() as c:
                row = await c.fetchrow("SELECT * FROM guild_settings WHERE guild_id = $1", guild_id)
                data = dict(DEFAULT_GUILD_SETTINGS)
                if row:
                    for k in DEFAULT_GUILD_SETTINGS:
                        if k in row and row[k] is not None:
                            data[k] = bool(row[k]) if k in ("always_on_247", "sponsorblock") else row[k]
        else:
            def _q():
                r = self._get_conn().execute(
                    "SELECT accent_color, prefix, default_volume, default_dsp, idle_timeout, "
                    "always_on_247, sponsorblock, dj_role_id, request_channel_id FROM guild_settings WHERE guild_id = ?",
                    (guild_id,),
                ).fetchone()
                d = dict(DEFAULT_GUILD_SETTINGS)
                if r:
                    keys = ("accent_color", "prefix", "default_volume", "default_dsp", "idle_timeout",
                            "always_on_247", "sponsorblock", "dj_role_id", "request_channel_id")
                    for k, v in zip(keys, r):
                        if v is not None:
                            d[k] = bool(v) if k in ("always_on_247", "sponsorblock") else v
                return d
            data = await self._run(_q)
        self._settings_cache[guild_id] = dict(data)
        return data

    async def update_guild_settings(self, guild_id: int, **kwargs) -> dict:
        cur = await self.get_guild_settings(guild_id)
        for k, v in kwargs.items():
            if k in DEFAULT_GUILD_SETTINGS:
                cur[k] = v
        if self._pg_pool:
            async with self._pg_pool.acquire() as c:
                await c.execute(
                    "INSERT INTO guild_settings (guild_id, accent_color, prefix, default_volume, default_dsp, "
                    "idle_timeout, always_on_247, sponsorblock, dj_role_id, request_channel_id) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) ON CONFLICT (guild_id) DO UPDATE SET "
                    "accent_color=$2, prefix=$3, default_volume=$4, default_dsp=$5, idle_timeout=$6, "
                    "always_on_247=$7, sponsorblock=$8, dj_role_id=$9, request_channel_id=$10",
                    guild_id, cur["accent_color"], cur["prefix"], int(cur["default_volume"]), cur["default_dsp"],
                    int(cur["idle_timeout"]), int(bool(cur["always_on_247"])), int(bool(cur["sponsorblock"])),
                    int(cur["dj_role_id"]), int(cur["request_channel_id"]),
                )
        else:
            def _u():
                conn = self._get_conn()
                conn.execute(
                    "INSERT INTO guild_settings (guild_id, accent_color, prefix, default_volume, default_dsp, "
                    "idle_timeout, always_on_247, sponsorblock, dj_role_id, request_channel_id) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(guild_id) DO UPDATE SET "
                    "accent_color=excluded.accent_color, prefix=excluded.prefix, default_volume=excluded.default_volume, "
                    "default_dsp=excluded.default_dsp, idle_timeout=excluded.idle_timeout, always_on_247=excluded.always_on_247, "
                    "sponsorblock=excluded.sponsorblock, dj_role_id=excluded.dj_role_id, request_channel_id=excluded.request_channel_id",
                    (guild_id, cur["accent_color"], cur["prefix"], int(cur["default_volume"]), cur["default_dsp"],
                     int(cur["idle_timeout"]), int(bool(cur["always_on_247"])), int(bool(cur["sponsorblock"])),
                     int(cur["dj_role_id"]), int(cur["request_channel_id"])),
                )
                conn.commit()
                self._maybe_checkpoint(conn)
            await self._run(_u)
        self._settings_cache[guild_id] = dict(cur)
        return cur

    # ── Likes Vault ───────────────────────────────────────────────────

    async def get_url_like_count(self, url: str) -> int:
        if not url:
            return 0
        if self._pg_pool:
            async with self._pg_pool.acquire() as c:
                return int(await c.fetchval("SELECT COUNT(*) FROM likes WHERE url = $1", url) or 0)
        return await self._run(lambda: int((self._get_conn().execute("SELECT COUNT(*) FROM likes WHERE url = ?", (url,)).fetchone() or [0])[0]))

    async def is_liked(self, user_id: int, url: str) -> bool:
        if self._pg_pool:
            async with self._pg_pool.acquire() as c:
                return (await c.fetchval("SELECT 1 FROM likes WHERE user_id=$1 AND url=$2", user_id, url)) is not None
        return await self._run(lambda: self._get_conn().execute("SELECT 1 FROM likes WHERE user_id=? AND url=?", (user_id, url)).fetchone() is not None)

    async def toggle_like(self, user_id: int, title: str, artist: str, url: str, duration: float = 0.0, thumbnail: str = "", provider: str = "YouTube") -> tuple[bool, int]:
        if self._pg_pool:
            async with self._pg_pool.acquire() as c:
                exists = await c.fetchval("SELECT 1 FROM likes WHERE user_id=$1 AND url=$2", user_id, url)
                if exists:
                    await c.execute("DELETE FROM likes WHERE user_id=$1 AND url=$2", user_id, url)
                    now_liked = False
                else:
                    await c.execute(
                        "INSERT INTO likes (user_id, title, artist, url, duration, thumbnail, provider) VALUES ($1,$2,$3,$4,$5,$6,$7)",
                        user_id, title, artist, url, float(duration or 0), thumbnail or "", provider or "YouTube",
                    )
                    now_liked = True
                total = int(await c.fetchval("SELECT COUNT(*) FROM likes WHERE user_id=$1", user_id) or 0)
                return now_liked, total
        def _t():
            conn = self._get_conn()
            if conn.execute("SELECT 1 FROM likes WHERE user_id=? AND url=?", (user_id, url)).fetchone():
                conn.execute("DELETE FROM likes WHERE user_id=? AND url=?", (user_id, url))
                ok = False
            else:
                conn.execute(
                    "INSERT INTO likes (user_id, title, artist, url, duration, thumbnail, provider) VALUES (?,?,?,?,?,?,?)",
                    (user_id, title, artist, url, duration or 0, thumbnail or "", provider or "YouTube"),
                )
                ok = True
            conn.commit()
            self._maybe_checkpoint(conn)
            total = conn.execute("SELECT COUNT(*) FROM likes WHERE user_id=?", (user_id,)).fetchone()[0]
            return ok, total
        return await self._run(_t)

    async def get_liked_songs(self, user_id: int) -> list[tuple]:
        if self._pg_pool:
            async with self._pg_pool.acquire() as c:
                rows = await c.fetch("SELECT url, title, artist, duration, thumbnail, provider FROM likes WHERE user_id=$1 ORDER BY liked_at DESC", user_id)
                return [tuple(r) for r in rows]
        return await self._run(lambda: self._get_conn().execute("SELECT url, title, artist, duration, thumbnail, provider FROM likes WHERE user_id=? ORDER BY liked_at DESC", (user_id,)).fetchall())

    async def get_random_liked(self, user_id: int):
        if self._pg_pool:
            async with self._pg_pool.acquire() as c:
                r = await c.fetchrow("SELECT url, title, artist, duration, thumbnail, provider FROM likes WHERE user_id=$1 ORDER BY RANDOM() LIMIT 1", user_id)
                return tuple(r) if r else None
        return await self._run(lambda: self._get_conn().execute("SELECT url, title, artist, duration, thumbnail, provider FROM likes WHERE user_id=? ORDER BY RANDOM() LIMIT 1", (user_id,)).fetchone())

    async def remove_liked(self, user_id: int, url: str) -> int:
        if self._pg_pool:
            async with self._pg_pool.acquire() as c:
                await c.execute("DELETE FROM likes WHERE user_id=$1 AND url=$2", user_id, url)
                return int(await c.fetchval("SELECT COUNT(*) FROM likes WHERE user_id=$1", user_id) or 0)
        def _r():
            conn = self._get_conn()
            conn.execute("DELETE FROM likes WHERE user_id=? AND url=?", (user_id, url))
            conn.commit()
            self._maybe_checkpoint(conn)
            return conn.execute("SELECT COUNT(*) FROM likes WHERE user_id=?", (user_id,)).fetchone()[0]
        return await self._run(_r)

    async def clear_liked(self, user_id: int) -> int:
        if self._pg_pool:
            async with self._pg_pool.acquire() as c:
                cnt = int(await c.fetchval("SELECT COUNT(*) FROM likes WHERE user_id=$1", user_id) or 0)
                await c.execute("DELETE FROM likes WHERE user_id=$1", user_id)
                return cnt
        def _cl():
            conn = self._get_conn()
            cnt = conn.execute("SELECT COUNT(*) FROM likes WHERE user_id=?", (user_id,)).fetchone()[0]
            conn.execute("DELETE FROM likes WHERE user_id=?", (user_id,))
            conn.commit()
            self._maybe_checkpoint(conn)
            return cnt
        return await self._run(_cl)

    # ── Analytics, Rotating Logs & /wrapped ───────────────────────────

    async def log_play(self, guild_id: int, user_id: int, user_name: str, title: str, artist: str, url: str, duration: float, bot_name: str, dur_str: str):
        ts = int(time.time())
        try:
            if self._pg_pool:
                async with self._pg_pool.acquire() as c:
                    await c.execute(
                        "INSERT INTO play_logs (guild_id, user_id, user_name, title, artist, url, duration, played_at) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)",
                        guild_id, user_id, user_name, title, artist, url, float(duration or 0), ts,
                    )
            else:
                def _lp():
                    conn = self._get_conn()
                    conn.execute(
                        "INSERT INTO play_logs (guild_id, user_id, user_name, title, artist, url, duration, played_at) VALUES (?,?,?,?,?,?,?,?)",
                        (guild_id, user_id, user_name, title, artist, url, float(duration or 0), ts),
                    )
                    conn.commit()
                    self._maybe_checkpoint(conn)
                await self._run(_lp)
            os.makedirs(LOG_DIR, exist_ok=True)
            lf = os.path.join(LOG_DIR, "studio_history.log")
            _rotate_log_if_needed(lf)
            with open(lf, "a", encoding="utf-8") as f:
                f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Bot={bot_name} | Guild={guild_id} | User={user_name} ({user_id}) | Track={title} - {artist} ({dur_str}) | URL={url}\n")
        except Exception as exc:
            print(f"[db] log_play warning: {exc}", flush=True)

    async def get_user_grouped_logs(self, guild_id: int, target_user_id: int | None = None) -> list[dict]:
        if self._pg_pool:
            async with self._pg_pool.acquire() as c:
                if target_user_id is not None:
                    urows = await c.fetch("SELECT user_id, MAX(user_name) u, COUNT(*) cnt, SUM(duration) dur FROM play_logs WHERE guild_id=$1 AND user_id=$2 GROUP BY user_id", guild_id, target_user_id)
                else:
                    urows = await c.fetch("SELECT user_id, MAX(user_name) u, COUNT(*) cnt, SUM(duration) dur FROM play_logs WHERE guild_id=$1 GROUP BY user_id ORDER BY cnt DESC", guild_id)
                out = []
                for r in urows:
                    songs = await c.fetch("SELECT title, artist, url, COUNT(*) cnt, MAX(played_at) ts FROM play_logs WHERE guild_id=$1 AND user_id=$2 GROUP BY title, artist, url ORDER BY cnt DESC, ts DESC LIMIT 5", guild_id, r["user_id"])
                    out.append({"user_id": r["user_id"], "user_name": r["u"] or "User", "total_plays": r["cnt"], "total_dur": float(r["dur"] or 0), "songs": [tuple(s) for s in songs]})
                return out
        def _q():
            conn = self._get_conn()
            if target_user_id is not None:
                urows = conn.execute("SELECT user_id, MAX(user_name), COUNT(*), SUM(duration) FROM play_logs WHERE guild_id=? AND user_id=? GROUP BY user_id", (guild_id, target_user_id)).fetchall()
            else:
                urows = conn.execute("SELECT user_id, MAX(user_name), COUNT(*), SUM(duration) FROM play_logs WHERE guild_id=? GROUP BY user_id ORDER BY COUNT(*) DESC", (guild_id,)).fetchall()
            out = []
            for uid, uname, cnt, dur in urows:
                songs = conn.execute("SELECT title, artist, url, COUNT(*) c, MAX(played_at) t FROM play_logs WHERE guild_id=? AND user_id=? GROUP BY title, artist ORDER BY c DESC, t DESC LIMIT 5", (guild_id, uid)).fetchall()
                out.append({"user_id": uid, "user_name": uname or "User", "total_plays": cnt, "total_dur": float(dur or 0), "songs": songs})
            return out
        return await self._run(_q)

    async def get_top_tracks(self, guild_id: int, limit: int = 10) -> list[tuple]:
        if self._pg_pool:
            async with self._pg_pool.acquire() as c:
                rows = await c.fetch("SELECT title, artist, MAX(url), COUNT(*) c, MAX(user_name) FROM play_logs WHERE guild_id=$1 GROUP BY title, artist ORDER BY c DESC LIMIT $2", guild_id, limit)
                return [tuple(r) for r in rows]
        return await self._run(lambda: self._get_conn().execute("SELECT title, artist, url, COUNT(*) c, MAX(user_name) FROM play_logs WHERE guild_id=? GROUP BY title, artist ORDER BY c DESC LIMIT ?", (guild_id, limit)).fetchall())

    async def get_recent_plays(self, guild_id: int, limit: int = 10) -> list[tuple]:
        if self._pg_pool:
            async with self._pg_pool.acquire() as c:
                rows = await c.fetch("SELECT user_name, title, artist, url, played_at FROM play_logs WHERE guild_id=$1 ORDER BY played_at DESC LIMIT $2", guild_id, limit)
                return [tuple(r) for r in rows]
        return await self._run(lambda: self._get_conn().execute("SELECT user_name, title, artist, url, played_at FROM play_logs WHERE guild_id=? ORDER BY played_at DESC LIMIT ?", (guild_id, limit)).fetchall())

    async def get_wrapped_stats(self, guild_id: int, user_id: int | None = None, days: int = 365) -> dict:
        since = int(time.time()) - days * 86400
        def _w():
            conn = self._get_conn()
            if user_id is not None:
                where, params = "guild_id=? AND user_id=? AND played_at>=?", (guild_id, user_id, since)
            else:
                where, params = "guild_id=? AND played_at>=?", (guild_id, since)
            tot_plays, tot_sec = conn.execute(f"SELECT COUNT(*), COALESCE(SUM(duration),0) FROM play_logs WHERE {where}", params).fetchone()
            top_artists = conn.execute(f"SELECT artist, COUNT(*) c FROM play_logs WHERE {where} GROUP BY artist ORDER BY c DESC LIMIT 5", params).fetchall()
            top_tracks = conn.execute(f"SELECT title, artist, COUNT(*) c FROM play_logs WHERE {where} GROUP BY title, artist ORDER BY c DESC LIMIT 5", params).fetchall()
            return {"total_plays": int(tot_plays or 0), "total_seconds": float(tot_sec or 0), "top_artists": top_artists, "top_tracks": top_tracks}
        if self._pg_pool:
            async with self._pg_pool.acquire() as c:
                if user_id is not None:
                    tot = await c.fetchrow("SELECT COUNT(*) p, COALESCE(SUM(duration),0) s FROM play_logs WHERE guild_id=$1 AND user_id=$2 AND played_at>=$3", guild_id, user_id, since)
                    ta = await c.fetch("SELECT artist, COUNT(*) c FROM play_logs WHERE guild_id=$1 AND user_id=$2 AND played_at>=$3 GROUP BY artist ORDER BY c DESC LIMIT 5", guild_id, user_id, since)
                    tt = await c.fetch("SELECT title, artist, COUNT(*) c FROM play_logs WHERE guild_id=$1 AND user_id=$2 AND played_at>=$3 GROUP BY title, artist ORDER BY c DESC LIMIT 5", guild_id, user_id, since)
                else:
                    tot = await c.fetchrow("SELECT COUNT(*) p, COALESCE(SUM(duration),0) s FROM play_logs WHERE guild_id=$1 AND played_at>=$2", guild_id, since)
                    ta = await c.fetch("SELECT artist, COUNT(*) c FROM play_logs WHERE guild_id=$1 AND played_at>=$2 GROUP BY artist ORDER BY c DESC LIMIT 5", guild_id, since)
                    tt = await c.fetch("SELECT title, artist, COUNT(*) c FROM play_logs WHERE guild_id=$1 AND played_at>=$2 GROUP BY title, artist ORDER BY c DESC LIMIT 5", guild_id, since)
                return {"total_plays": int(tot["p"]), "total_seconds": float(tot["s"]), "top_artists": [tuple(r) for r in ta], "top_tracks": [tuple(r) for r in tt]}
        return await self._run(_w)

    async def close(self):
        if self._pg_pool:
            await self._pg_pool.close()
            self._pg_pool = None
        def _c():
            if self._conn is not None:
                try:
                    self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None
        await self._run(_c)
        self._executor.shutdown(wait=False)


db = AsyncStudioDB()
