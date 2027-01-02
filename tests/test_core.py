"""Core unit tests for SoundDeck scoring, scrubbers, LRC parsing, Amazon embeds, and asset colors."""
from utils.audio_source import AudioSourceManager, MATCHER_VERSION, is_suspicious_artist_or_title
from uni_music_links import _AmazonEmbedParser, is_yt_playlist_url
from cogs.lyrics import _sanitize_lyrics_query, _parse_lrc_timestamps
from scripts.generate_assets import parse_hex


def test_matcher_version():
    assert MATCHER_VERSION >= 3


def test_title_and_artist_scrubbers():
    assert AudioSourceManager._clean_song_title("Tunak Tunak Tun Video") == "Tunak Tunak Tun"
    assert AudioSourceManager._clean_song_title("Video Games") == "Video Games"
    assert AudioSourceManager._clean_song_title("Go Goa Gone - Babaji Ki Booti New Song") == "Go Goa Gone - Babaji Ki Booti"
    assert AudioSourceManager._clean_artist_label("Daler Mehndi Music") == "Daler Mehndi"
    assert AudioSourceManager._clean_artist_label("Sony Music India") == "Sony Music India"


def test_official_scorer_blocks_fake_vevo_and_unofficial():
    entries = [
        {"title": "Justice | Flower In A Hurricane (UnOfficial Music Video)", "uploader": "Lord VEVO", "duration": 225, "view_count": 3100000},
        {"title": "Justice - Flower In A Hurricane (Lyrics)", "uploader": "7clouds", "duration": 225, "view_count": 500000},
        {"title": "Justice - Flower In A Hurricane (ft Tame Impala) [from GTAVI]", "uploader": "Justice", "duration": 225, "view_count": 46000000},
    ]
    ranked = sorted(
        enumerate(entries),
        key=lambda p: AudioSourceManager._score_metadata_candidate(p[1], p[0], "Flower In A Hurricane", "Justice", 0),
        reverse=True,
    )
    assert ranked[0][1]["uploader"] == "Justice"
    assert AudioSourceManager._score_metadata_candidate(entries[0], 0, "Flower In A Hurricane", "Justice", 0) < -1000


def test_suspicious_liked_detector():
    assert is_suspicious_artist_or_title("Vibe Music", "Song") is True
    assert is_suspicious_artist_or_title("Justice", "Flower In A Hurricane") is False


def test_lyrics_sanitizer_and_lrc():
    _, _, variants = _sanitize_lyrics_query("Go Goa Gone - Babaji Ki Booti New", "Sony")
    assert "Babaji Ki Booti" in variants
    assert _parse_lrc_timestamps("[00:12.50] Hello\n[01:05.00] World") == [(12.5, "Hello"), (65.0, "World")]


def test_amazon_embed_parser_and_yt_playlist_guard():
    sample = '<div class="trackListTitle"><a href="?trackAsin=B0HM59VG7W">Flower In A Hurricane</a></div><div class="trackListArtist"><a>Justice</a></div>'
    p = _AmazonEmbedParser()
    p.feed(sample)
    assert p.tracks[0]["title"] == "Flower In A Hurricane" and p.tracks[0]["artist"] == "Justice"
    assert is_yt_playlist_url("https://www.youtube.com/playlist?list=PL123") is True
    assert is_yt_playlist_url("https://www.youtube.com/watch?v=abc&list=RDabc") is False


def test_hex_parser():
    assert parse_hex("#00E5FF") == (0, 229, 255)


def test_import_payload_json_m3u8_txt():
    from utils.permissions import parse_import_payload
    j = b'{"format":"sounddeck-v1","tracks":[{"title":"Track A","artist":"Artist A","url":"https://youtube.com/watch?v=123","duration":180}]}'
    assert parse_import_payload("queue.json", j)[0]["title"] == "Track A"
    m = b"#EXTM3U\n#EXTINF:210,Daft Punk - One More Time\nhttps://youtube.com/watch?v=abc\n"
    mp = parse_import_payload("list.m3u8", m)
    assert mp[0]["artist"] == "Daft Punk" and mp[0]["title"] == "One More Time" and mp[0]["duration"] == 210.0
    t = b"MGMT - Little Dark Age\nJust a song\n"
    tp = parse_import_payload("songs.txt", t)
    assert tp[0]["artist"] == "MGMT" and tp[1]["title"] == "Just a song"


def test_dj_and_same_vc_permissions():
    import types
    from utils.permissions import check_member_control_access

    ch_a = types.SimpleNamespace(id=10, members=[])
    ch_b = types.SimpleNamespace(id=20, members=[])
    role_dj = types.SimpleNamespace(id=99)

    admin = types.SimpleNamespace(id=1, bot=False, roles=[], voice=None, guild_permissions=types.SimpleNamespace(administrator=True, manage_guild=True))
    outsider = types.SimpleNamespace(id=2, bot=False, roles=[], voice=types.SimpleNamespace(channel=ch_b), guild_permissions=types.SimpleNamespace(administrator=False, manage_guild=False))
    listener1 = types.SimpleNamespace(id=3, bot=False, roles=[], voice=types.SimpleNamespace(channel=ch_a), guild_permissions=types.SimpleNamespace(administrator=False, manage_guild=False))
    listener2 = types.SimpleNamespace(id=4, bot=False, roles=[role_dj], voice=types.SimpleNamespace(channel=ch_a), guild_permissions=types.SimpleNamespace(administrator=False, manage_guild=False))
    ch_a.members = [listener1, listener2]
    track = types.SimpleNamespace(requester=types.SimpleNamespace(id=999))

    assert check_member_control_access(admin, ch_a, track, dj_role_id=99)[0] is True
    assert check_member_control_access(outsider, ch_a, track, dj_role_id=0)[0] is False
    assert check_member_control_access(listener1, ch_a, track, dj_role_id=99)[0] is False
    assert check_member_control_access(listener2, ch_a, track, dj_role_id=99)[0] is True


def test_guild_settings_sqlite_roundtrip(tmp_path):
    import asyncio
    from utils.database import AsyncStudioDB

    async def _run():
        sdb = AsyncStudioDB(str(tmp_path / "test.db"))
        await sdb.init()
        saved = await sdb.update_guild_settings(12345, accent_color="#FF344E", default_volume=75, default_dsp="bass", always_on_247=True, sponsorblock=False, dj_role_id=555, request_channel_id=777)
        loaded = await sdb.get_guild_settings(12345)
        await sdb.close()
        assert saved == loaded and loaded["accent_color"] == "#FF344E" and loaded["always_on_247"] is True and loaded["sponsorblock"] is False

    asyncio.run(_run())


def test_wavelink_vs_native_telemetry_helpers():
    import types
    from cogs.telemetry import TelemetryCog

    wl_vc = types.SimpleNamespace(playing=True, paused=False, ping=28)
    nat_vc = types.SimpleNamespace(is_playing=lambda: True, is_paused=lambda: False, latency=0.032)
    assert TelemetryCog._vc_active(wl_vc) is True and TelemetryCog._vc_ping_ms(wl_vc) == 28.0
    assert TelemetryCog._vc_active(nat_vc) is True and abs(TelemetryCog._vc_ping_ms(nat_vc) - 32.0) < 0.01


def test_lavalink_player_polymorphic_methods():
    import asyncio, types
    from utils.lavalink_player import LavalinkPlayer

    skipped = []
    class FakeWL:
        playing = True
        paused = False
        ping = 19
        async def skip(self, force=True):
            skipped.append(force)

    wl = FakeWL()
    assert LavalinkPlayer._vc_is_playing(wl) is True
    assert LavalinkPlayer._vc_is_paused(wl) is False
    bot = types.SimpleNamespace(brand=None, get_guild=lambda _i: None, _players={})
    lp = LavalinkPlayer(bot, 1)
    asyncio.run(lp._vc_stop(wl))
    assert skipped == [True]


def test_color_pack_includes_paused_png(tmp_path):
    import os
    from scripts.generate_assets import generate_color_pack
    pack = generate_color_pack("#FF344E", str(tmp_path))
    for k in ("banner", "paused", "eq_live", "knob", "loading"):
        assert k in pack and os.path.isfile(pack[k])


def test_plain_search_blocks_unrequested_remix():
    from utils.audio_source import AudioSourceManager
    entries = [
        {"title": "Flower In A Hurricane (BTSM REMIX)", "uploader": "BTSM", "duration": 231, "view_count": 900000},
        {"title": "Justice - Flower In A Hurricane (ft Tame Impala)", "uploader": "Justice", "duration": 221, "view_count": 46000000},
    ]
    w = AudioSourceManager._pick_official_entry(entries, "flower in a hurricane")
    assert w and "remix" not in w["title"].lower()


def test_queue_finished_uses_paused_banner():
    import types
    from utils.config import BotBrandConfig
    from utils.player_ui import QueueFinishedLayout, build_banner_file
    brand = BotBrandConfig(1)
    bot = types.SimpleNamespace(brand=brand, get_guild=lambda _i: None, _players={})
    player = types.SimpleNamespace(guild_id=1, history=[], guild_accent_hex="", guild_accent_color=None, brand=brand, bot=bot)
    cog = types.SimpleNamespace(brand=brand, bot=bot)
    qf = QueueFinishedLayout(cog, player, None)
    bf = build_banner_file(brand, player, True)
    if bf is not None:
        assert f"attachment://{bf.filename}" in str(qf.to_components())


def test_lavalink_pause_snapshots_position():
    import asyncio, time, types
    from utils.lavalink_player import LavalinkPlayer

    class FakeWL:
        playing = True
        paused = False
        position = 50250
        async def pause(self, state):
            self.paused = state

    wl = FakeWL()
    guild = types.SimpleNamespace(voice_client=wl)
    bot = types.SimpleNamespace(brand=None, get_guild=lambda _i: guild, _players={}, change_presence=lambda **_k: asyncio.sleep(0))
    lp = LavalinkPlayer(bot, 1)
    lp.elapsed_offset = 29.0
    lp.start_time = time.time()
    lp._get_voice_client = lambda: wl
    asyncio.run(lp.pause())
    assert abs(lp.elapsed_offset - 50.25) < 0.01


def test_ssrf_url_filter():
    from utils.permissions import is_safe_public_url
    assert is_safe_public_url("blinding lights")[0] is True
    assert is_safe_public_url("https://open.spotify.com/track/123")[0] is True
    assert is_safe_public_url("http://169.254.169.254/latest/meta-data/")[0] is False
    assert is_safe_public_url("http://127.0.0.1:2333/version")[0] is False
    assert is_safe_public_url("http://100.115.194.103:8080/")[0] is False
    assert is_safe_public_url("file:///etc/passwd")[0] is False
    assert is_safe_public_url("http://localhost:8001/")[0] is False


def test_sliding_cooldown():
    from utils.permissions import check_cooldown
    assert check_cooldown("unit_test_bucket", 42, 10.0)[0] is True
    allowed, retry = check_cooldown("unit_test_bucket", 42, 10.0)
    assert allowed is False and retry > 0


def test_import_strips_ssrf_urls():
    from utils.permissions import parse_import_payload
    bad = b"#EXTM3U\nhttp://169.254.169.254/latest\nhttps://www.youtube.com/watch?v=abc\n"
    rows = parse_import_payload("test.m3u8", bad)
    assert len(rows) == 1 and rows[0]["url"] == "https://www.youtube.com/watch?v=abc"


def test_dockerfile_uses_non_root_user():
    df = open("Dockerfile", "r", encoding="utf-8").read()
    assert "USER sounddeck" in df



def test_is_bot_owner_enforcement():
    import asyncio, types
    import utils.permissions as up
    orig = set(up.BOT_OWNER_IDS)
    try:
        up.BOT_OWNER_IDS.clear()
        up.BOT_OWNER_IDS.add(111)
        bot = types.SimpleNamespace(is_owner=lambda _u: asyncio.sleep(0, result=False))
        assert asyncio.run(up.is_bot_owner(bot, types.SimpleNamespace(id=111))) is True
        assert asyncio.run(up.is_bot_owner(bot, types.SimpleNamespace(id=222))) is False
    finally:
        up.BOT_OWNER_IDS.clear()
        up.BOT_OWNER_IDS.update(orig)


def test_blocks_akustik_unless_requested():
    from utils.audio_source import AudioSourceManager
    entries = [
        {"title": "Bengü - Saygımdan (Akustik)", "uploader": "Bengü", "duration": 230, "view_count": 50000000},
        {"title": "Bengü - Saygımdan", "uploader": "Bengü", "duration": 245, "view_count": 40000000},
    ]
    w = AudioSourceManager._pick_official_entry(entries, "saygimdan")
    assert w and "akustik" not in w["title"].lower()
    w_req = AudioSourceManager._pick_official_entry(entries, "saygimdan akustik")
    assert w_req and "akustik" in w_req["title"].lower()


def test_empty_channel_grace_does_not_self_cancel(monkeypatch):
    import asyncio, types
    import cogs.music as music_mod
    from utils.player import MusicPlayer

    events = []
    class FakeChan:
        id = 100
        members = []
        async def edit(self, status=None):
            await asyncio.sleep(0)
            events.append(("status", status))

    class FakeVC:
        channel = FakeChan()
        async def disconnect(self, force=False):
            await asyncio.sleep(0)
            events.append(("vc_disconnect", force))

    class FakeMsg:
        channel = types.SimpleNamespace(id=200)
        async def delete(self):
            await asyncio.sleep(0)
            events.append(("msg_delete", True))

    async def fake_gs(_gid):
        return {"always_on_247": False, "idle_timeout": 30}

    orig_sleep = asyncio.sleep
    async def fast_sleep(_sec):
        await orig_sleep(0)

    monkeypatch.setattr(music_mod.db, "get_guild_settings", fake_gs)
    monkeypatch.setattr(music_mod.asyncio, "sleep", fast_sleep)

    async def _run():
        vc = FakeVC()
        bot = types.SimpleNamespace(brand=None, get_guild=lambda _i: None, _players={}, change_presence=lambda **_k: asyncio.sleep(0))
        player = MusicPlayer(bot, 1)
        bot._players[1] = player
        player._get_voice_client = lambda: vc
        player.controller_message = FakeMsg()
        player.controller_channel = 200
        cog = music_mod.MusicCog(bot)
        task = asyncio.create_task(cog._empty_channel_grace(player, vc.channel))
        player.empty_channel_timer = task
        await task
        assert not task.cancelled()
        assert ("status", None) in events
        assert ("vc_disconnect", True) in events
        assert ("msg_delete", True) in events
        assert player.controller_message is None
        assert player.empty_channel_timer is None

    asyncio.run(_run())


def test_idle_check_does_not_self_cancel_and_cleans_vc_none(monkeypatch):
    import asyncio, time, types
    import utils.player as player_mod

    events = []
    class FakeMsg:
        async def delete(self):
            await asyncio.sleep(0)
            events.append("msg_deleted")

    async def fake_gs(_gid):
        return {"always_on_247": False, "idle_timeout": 30}

    orig_sleep = asyncio.sleep
    async def fast_sleep(_sec):
        await orig_sleep(0)

    monkeypatch.setattr(player_mod.db, "get_guild_settings", fake_gs)
    monkeypatch.setattr(player_mod.asyncio, "sleep", fast_sleep)

    async def _run():
        presence_calls = []
        async def fake_presence(**_k):
            await asyncio.sleep(0)
            presence_calls.append(True)

        bot = types.SimpleNamespace(brand=None, get_guild=lambda _i: None, _players={}, change_presence=fake_presence)
        player = player_mod.MusicPlayer(bot, 9)
        bot._players[9] = player
        player._get_voice_client = lambda: None
        player.controller_message = FakeMsg()
        player._last_activity = time.time() - 200
        player._idle_since = player._last_activity
        task = asyncio.create_task(player._idle_check())
        player._idle_task = task
        await task
        assert not task.cancelled()
        assert events == ["msg_deleted"]
        assert presence_calls == [True]
        assert player.controller_message is None

    asyncio.run(_run())


def test_lavalink_sleep_task_does_not_self_cancel():
    import asyncio, types
    from utils.lavalink_player import LavalinkPlayer

    events = []
    async def _run():
        async def fake_presence(**_k):
            await asyncio.sleep(0)
            events.append("presence")
        bot = types.SimpleNamespace(brand=None, get_guild=lambda _i: None, _players={}, change_presence=fake_presence)
        lp = LavalinkPlayer(bot, 7)
        async def _sleep_trigger():
            await lp.disconnect()
        t = asyncio.create_task(_sleep_trigger())
        lp._sleep_task = t
        await t
        assert not t.cancelled()
        assert events == ["presence"]
        assert lp._sleep_task is None

    asyncio.run(_run())


def test_smart_pause_rules_and_watchdog_sweep(monkeypatch):
    import asyncio, time, types
    import cogs.music as music_mod
    from utils.player import MusicPlayer

    async def fake_gs_off(_gid):
        return {"always_on_247": False, "idle_timeout": 180}

    async def fake_gs_247(_gid):
        return {"always_on_247": True, "idle_timeout": 180}

    monkeypatch.setattr(music_mod.db, "get_guild_settings", fake_gs_off)

    async def _run():
        pauses, resumes, disconnects = [], [], []
        guild = types.SimpleNamespace(id=1, voice_client=None)
        requester = types.SimpleNamespace(id=10, bot=False, guild=guild)
        other = types.SimpleNamespace(id=20, bot=False, guild=guild)
        bot_user = types.SimpleNamespace(id=999, bot=True, guild=guild)
        chan = types.SimpleNamespace(id=50, members=[bot_user, requester, other], edit=lambda **_k: asyncio.sleep(0))
        vc = types.SimpleNamespace(channel=chan, disconnect=lambda **_k: asyncio.sleep(0))
        guild.voice_client = vc
        bot = types.SimpleNamespace(user=bot_user, guilds=[guild], brand=None, get_guild=lambda _i: guild, _players={}, change_presence=lambda **_k: asyncio.sleep(0))
        player = MusicPlayer(bot, 1)
        bot._players[1] = player
        player.current = types.SimpleNamespace(requester=requester)
        player._get_voice_client = lambda: vc

        async def _pause(auto=False, allowed_users=None):
            player.is_paused = True
            player.auto_paused = auto
            player._auto_pause_user_ids = set(allowed_users or ())
            pauses.append((auto, set(allowed_users or ())))

        async def _resume():
            player.is_paused = False
            player.auto_paused = False
            resumes.append(True)

        async def _disc(*_a, **_k):
            disconnects.append(True)

        player.pause = _pause
        player.resume = _resume
        player.disconnect = _disc

        cog = music_mod.MusicCog(bot)
        before_in = types.SimpleNamespace(channel=chan)
        after_out = types.SimpleNamespace(channel=None)

        # 1. Multi-human VC: requester leaves, other remains -> MUST NOT pause
        chan.members = [bot_user, other]
        await cog.on_voice_state_update(requester, before_in, after_out)
        assert pauses == []

        # 2. Alone listener leaves -> auto-pause + allowed={leaving, requester} + timer armed
        chan.members = [bot_user]
        await cog.on_voice_state_update(other, before_in, after_out)
        assert len(pauses) == 1 and pauses[0] == (True, {10, 20})
        assert player.empty_channel_timer is not None

        # 3. Different user joins -> cancels timer, stays paused
        stranger = types.SimpleNamespace(id=30, bot=False, guild=guild)
        chan.members = [bot_user, stranger]
        await cog.on_voice_state_update(stranger, after_out, before_in)
        assert player.empty_channel_timer is None and player.is_paused is True and resumes == []

        # 4. Original requester rejoins -> auto-resumes immediately
        chan.members = [bot_user, stranger, requester]
        await cog.on_voice_state_update(requester, after_out, before_in)
        assert len(resumes) == 1 and player.is_paused is False

        # 5. Manual pause + join -> stays paused
        player.is_paused = True
        player.auto_paused = False
        await cog.on_voice_state_update(other, after_out, before_in)
        assert len(resumes) == 1 and player.is_paused is True

        # 6. Dropped VOICE_STATE_UPDATE: watchdog auto-pauses & disconnects after 180s
        player.is_paused = False
        player.current = types.SimpleNamespace(requester=requester)
        chan.members = [bot_user]
        player._empty_since = time.time() - 185
        await cog._sweep_voice_and_players()
        assert len(pauses) == 2 and disconnects == [True]

        # 7. always_on_247=True -> watchdog MUST NOT disconnect empty VC
        monkeypatch.setattr(music_mod.db, "get_guild_settings", fake_gs_247)
        player._empty_since = time.time() - 500
        await cog._sweep_voice_and_players()
        assert disconnects == [True]

    asyncio.run(_run())


def test_queue_finished_mobile_buttons_compact():
    import types
    import discord
    from utils.config import BotBrandConfig
    from utils.player_ui import QueueFinishedLayout

    brand = BotBrandConfig(1)
    bot = types.SimpleNamespace(brand=brand, get_guild=lambda _i: None, _players={})
    player = types.SimpleNamespace(guild_id=1, history=[], guild_accent_hex="", guild_accent_color=None, brand=brand, bot=bot)
    cog = types.SimpleNamespace(brand=brand, bot=bot)
    qf = QueueFinishedLayout(cog, player, None)
    for item in qf.children:
        for sub in (getattr(item, "children", None) or []):
            if isinstance(sub, discord.ui.ActionRow):
                for btn in sub.children:
                    if isinstance(btn, discord.ui.Button) and btn.emoji is not None:
                        assert (btn.label or "").strip().lower() not in ("logs", "leave", "disconnect", "exit")


def test_no_duplicate_cooldown_guards_in_music_cog():
    src = open("cogs/music.py", "r", encoding="utf-8").read()
    assert src.count('check_cooldown("refetch"') == 1
    assert src.count('check_cooldown("export"') == 1
    assert src.count('check_cooldown("import"') == 1


def test_bot_vc_leave_preserves_queue_finished_card():
    import asyncio, time, types
    import cogs.music as music_mod
    from utils.player import MusicPlayer

    async def _run():
        stops = []
        guild = types.SimpleNamespace(id=55, voice_client=None)
        bot_user = types.SimpleNamespace(id=999, bot=True, guild=guild)
        chan = types.SimpleNamespace(id=77, guild=guild, edit=lambda **_k: asyncio.sleep(0))
        bot = types.SimpleNamespace(user=bot_user, guilds=[guild], brand=None, get_guild=lambda _i: guild, _players={}, change_presence=lambda **_k: asyncio.sleep(0))
        player = MusicPlayer(bot, 55)
        bot._players[55] = player
        player.current = None
        player.controller_message = types.SimpleNamespace(id=1234)
        player._last_activity = time.time() - 500
        player._idle_since = None

        async def fake_stop(*_a, **_k):
            stops.append(True)

        async def fake_idle():
            await asyncio.sleep(10)

        player.stop = fake_stop
        player._idle_check = fake_idle
        cog = music_mod.MusicCog(bot)
        before_in = types.SimpleNamespace(channel=chan)
        after_out = types.SimpleNamespace(channel=None)

        await cog.on_voice_state_update(bot_user, before_in, after_out)
        assert stops == []
        assert player.controller_message is not None
        assert player._idle_since is not None and (time.time() - player._idle_since) < 5.0
        if player._idle_task and not player._idle_task.done():
            player._idle_task.cancel()

    asyncio.run(_run())


def test_autoplay_recovers_edit_seed_from_description(monkeypatch):
    import asyncio
    from utils.audio_source import AudioSourceManager

    class FakeYDL:
        def __init__(self, _opts):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *_a):
            return False
        def extract_info(self, _url, download=False):
            return {
                "title": "Rockstar | Billy Hargrove (Stranger Things)",
                "uploader": "TheNerdMaster",
                "description": "Footage : Stranger Things\nMusic : Post Malone - Rockstar (Stranger Things C418 Remix)\nSoftware : Premiere",
            }

    import utils.audio_source as as_mod
    monkeypatch.setattr(as_mod.yt_dlp, "YoutubeDL", FakeYDL)
    sm = AudioSourceManager()
    artist, title = asyncio.run(sm._recover_yt_song_seed("https://www.youtube.com/watch?v=0scMZIDBLMg", "Rockstar"))
    assert artist == "Post Malone" and title == "Rockstar"


def test_rb_stopword_match_and_feature_dist():
    from utils.audio_source import _rb_artist_matches, _rb_feature_dist
    assert _rb_artist_matches("The Police", [{"name": "The Police"}]) is True
    assert _rb_artist_matches("The Police", [{"name": "The Weeknd"}]) is False
    assert _rb_artist_matches("Post Malone", [{"name": "Post Malone"}, {"name": "21 Savage"}]) is True
    seed = {"energy": 0.45, "valence": 0.50, "danceability": 0.55, "acousticness": 0.45, "tempo": 96}
    ballad = {"energy": 0.47, "valence": 0.52, "danceability": 0.54, "acousticness": 0.42, "tempo": 99}
    dance_pop = {"energy": 0.90, "valence": 0.85, "danceability": 0.82, "acousticness": 0.03, "tempo": 132}
    assert _rb_feature_dist(seed, ballad) < _rb_feature_dist(seed, dance_pop)


def test_archive_label_vevo_splits_artist_and_title():
    from utils.audio_source import AudioSourceManager
    t1, a1 = AudioSourceManager._parse_title_and_artist(
        {"title": "Harold Faltermeyer - Top Gun Anthem", "uploader": "LegacyRecordingsVEVO"}
    )
    assert t1 == "Top Gun Anthem" and a1 == "Harold Faltermeyer"

    t2, a2 = AudioSourceManager._parse_title_and_artist(
        {"title": "Taylor Swift - Blank Space (Official Video)", "uploader": "TaylorSwiftVEVO"}
    )
    assert t2 == "Blank Space" and a2 == "Taylor Swift"

    t3, a3 = AudioSourceManager._parse_title_and_artist(
        {"title": "Go Goa Gone - Babaji Ki Booti", "uploader": "Sony Music India"}
    )
    assert t3 == "Go Goa Gone - Babaji Ki Booti" and a3 == "Sony Music India"


def test_player_connect_retries_once_on_timeout(monkeypatch):
    import asyncio, types
    import utils.player as player_mod

    orig_sleep = asyncio.sleep
    async def fast_sleep(_s):
        await orig_sleep(0)

    monkeypatch.setattr(player_mod.asyncio, "sleep", fast_sleep)

    async def _run():
        attempts = []
        class FakeVC:
            channel = None
            def is_connected(self):
                return True
            async def disconnect(self, force=False):
                await orig_sleep(0)

        class FakeChan:
            async def connect(self, self_deaf=True, timeout=15.0):
                attempts.append(timeout)
                if len(attempts) == 1:
                    raise TimeoutError("handshake timeout")
                return FakeVC()

        bot = types.SimpleNamespace(brand=None, get_guild=lambda _i: None, _players={})
        pl = player_mod.MusicPlayer(bot, 42)
        await pl.connect(FakeChan())
        assert attempts == [15.0, 20.0]

    asyncio.run(_run())


def test_is_youtube_url_strict_host_check():
    from utils.audio_source import _is_youtube_url
    assert _is_youtube_url("https://www.youtube.com/watch?v=0scMZIDBLMg") is True
    assert _is_youtube_url("https://music.youtube.com/watch?v=0scMZIDBLMg") is True
    assert _is_youtube_url("https://youtu.be/0scMZIDBLMg") is True
    assert _is_youtube_url("https://evil.com/?q=youtube.com") is False
    assert _is_youtube_url("https://evil-youtube.com/watch?v=0scMZIDBLMg") is False
    assert _is_youtube_url("http://youtube.com.evil.com/watch?v=0scMZIDBLMg") is False
    assert _is_youtube_url("javascript://youtube.com/%0aalert(1)") is False
    assert _is_youtube_url("") is False


def test_dsp_presets_have_no_pumping_compand():
    from utils.audio_source import DSP_PRESETS, build_ffmpeg_options
    for mode, (_name, _spec, _spd, af) in DSP_PRESETS.items():
        assert "compand" not in af, f"{mode} still uses pumping compand"
        if mode != "flat":
            assert "alimiter=limit=0.95:attack=5:release=50:level=disabled" in af
    assert "-threads 1" in build_ffmpeg_options("studio")
    assert "volume=-3dB" in build_ffmpeg_options("bass")
    assert "volume=-2dB" in build_ffmpeg_options("vocal")


def test_lyrics_paginate_and_lrc_edge_cases():
    from cogs.lyrics import LyricsCog, _parse_lrc_timestamps

    # Empty and whitespace-only lyrics return no pages.
    assert LyricsCog._paginate("") == []
    assert LyricsCog._paginate("   \n\n  ") == []

    # Long multi-line text splits across multiple pages.
    lines = [f"Line {i:03d} " + ("x" * 100) for i in range(30)]
    pages = LyricsCog._paginate("\n".join(lines))
    assert len(pages) >= 2
    assert all(p.strip() for p in pages)

    # Single line longer than page limit is kept intact on its own page.
    long_line = "a" * 1600
    assert LyricsCog._paginate(long_line) == [long_line]

    # Malformed LRC lines are skipped and multi-digit minutes are parsed.
    lrc = "\n".join([
        "not a timestamp",
        "[bad:00.00] Ignored",
        "[00:05.00]",
        "[12:34.50] Multi digit",
        "[100:01.25] Three digit",
    ])
    assert _parse_lrc_timestamps(lrc) == [
        (754.5, "Multi digit"),
        (6001.25, "Three digit"),
    ]
    assert _parse_lrc_timestamps("") == []


def test_load_locale_fallback_and_t():
    import utils.config as cfg

    orig_cache = dict(cfg._LOCALE_CACHE)
    try:
        cfg._LOCALE_CACHE.clear()
        en = dict(cfg.load_locale("en"))
        assert isinstance(en, dict) and "alert_title" in en

        cfg._LOCALE_CACHE.clear()
        fallback = cfg.load_locale("xx_missing_locale")
        assert fallback == en

        cfg._LOCALE_CACHE.clear()
        hi = cfg.load_locale("hi")
        assert isinstance(hi, dict) and set(hi.keys()) == set(en.keys())

        cfg._LOCALE_CACHE.clear()
        assert cfg.t("nonexistent_key_123", "Fallback Text") == "Fallback Text"
        assert cfg.t("nonexistent_key_123") == "nonexistent_key_123"
    finally:
        cfg._LOCALE_CACHE.clear()
        cfg._LOCALE_CACHE.update(orig_cache)


def test_case_insensitive_prefix_and_vars():
    import asyncio, types
    import main as main_mod

    mn_src = open("main.py", "r", encoding="utf-8").read()
    mc_src = open("cogs/music.py", "r", encoding="utf-8").read()
    cc_src = open("cogs/config_cog.py", "r", encoding="utf-8").read()
    assert '"case_insensitive": True' in mn_src
    assert 'src_key = (source or "queue").strip().lower()' in mc_src
    assert 'sc_key = (scope or "me").strip().lower()' in mc_src
    assert "dsp_key = default_dsp.strip().lower()" in cc_src

    bot = types.SimpleNamespace(brand=types.SimpleNamespace(prefix="sd"), user=types.SimpleNamespace(id=1))
    msg = types.SimpleNamespace(guild=None, content="Sd STATS")
    pfxs = asyncio.run(main_mod._dynamic_prefix(bot, msg))
    assert "Sd " in pfxs and "Sd" in pfxs and "SD " in pfxs and "sd " in pfxs
