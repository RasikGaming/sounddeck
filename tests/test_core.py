"""Core unit tests for SoundDeck scoring, scrubbers, LRC parsing, Amazon embeds, and asset colors."""
from utils.audio_source import AudioSourceManager, MATCHER_VERSION, is_suspicious_artist_or_title
from utils.universal_links import _AmazonEmbedParser, is_yt_playlist_url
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
