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


def test_ssrf_url_filter():
    from utils.permissions import is_safe_public_url
    assert is_safe_public_url("blinding lights")[0] is True
    assert is_safe_public_url("https://open.spotify.com/track/123")[0] is True
    assert is_safe_public_url("http://169.254.169.254/latest/meta-data/")[0] is False
    assert is_safe_public_url("http://127.0.0.1:2333/version")[0] is False
    assert is_safe_public_url("http://100.115.194.103:8080/")[0] is False
    assert is_safe_public_url("file:///etc/passwd")[0] is False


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
    assert "USER sounddeck" in open("Dockerfile", "r", encoding="utf-8").read()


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
