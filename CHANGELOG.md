# Changelog
## v1.2.11 - 2027-01-02
- Enabled `case_insensitive=True` on `SoundDeckBot` and mixed-case matching in `_dynamic_prefix()` so `pstats`, `Pstats`, `PSTATS`, `p stats`, `P stats`, and mixed-case multi-char prefixes all work consistently.
- Normalized prefix argument casing (with explicit validation errors) on `/export` (`source`), `/wrapped` (`scope`), and `/config` (`default_dsp`).

## v1.2.9 - 2026-12-24
- Eliminated first-30s volume pumping and clipping by replacing aggressive `compand` upward compression across all DSP presets with transparent `alimiter=limit=0.95:attack=5:release=50:level=disabled` + pre-gain headroom (`-3dB` Bass, `-2dB` Vocal).
- Reduced intro stutter/contention by switching FFmpeg to `-threads 1`, adding `-rw_timeout 5000000` on remote fallback streams, and delaying next-track prefetch from `2.0s` to `12.0s`.
- Fixed CodeQL alert #8 (`py/incomplete-url-substring-sanitization`) in `utils/audio_source.py` with strict `urlparse()` + exact YouTube hostname allowlist (`_is_youtube_url`).

## v1.2.8 - 2026-12-24
- Fixed unhandled voice `TimeoutError` / `ClientException` crashing `/play`, `/join`, `/playliked`, `/import`, and Liked `Queue All`; added stale-`vc` cleanup + automatic 2-attempt retry in `MusicPlayer.connect()`.
- Added explicit failure diagnostics for `_start_playback()` (`no stream_url`, `vc disconnected`, `empty audio`, `vc.play() failed`), stopped autoplay loops when `vc.is_connected()` is false, and blocked caching empty `stream_url` entries in `_download_target()`.
- Fixed `_parse_title_and_artist()` on archive-label VEVO channels (e.g. `LegacyRecordingsVEVO`) and spaceless `ArtistVEVO` channels (preserving `Movie - Song` labels like Sony Music India).
- Added `instrumentalness` (`1.4x`) + raised `valence` (`2.0x`) weight in ReccoBeats scoring and bumped ReccoBeats timeout `4.0s` -> `6.0s`.

## v1.2.7 - 2026-12-23
- Replaced dead ListenBrainz/MusicBrainz/Deezer quoted search calls with Deezer Artist Radio (`limit=40`) re-ranked by cached, rate-limited ReccoBeats audio-feature distance + popularity tie-break (plus guaranteed fallback so autoplay never returns empty).
- Fixed `"the"` stopword artist matching bug in ReccoBeats lookups and added optional zero-default `LASTFM_API_KEY` (`track.getSimilar`) support.

## v1.2.6 - 2026-12-23
- Added genre-agnostic `_recover_yt_song_seed()` using YouTube Content-ID tags and description credit lines (`Music/Song/Track/Audio/BGM/OST : Artist - Song`) so fan edits/AMVs/GMVs seed autoplay from the real song instead of the uploader channel.
- Expanded ListenBrainz Labs `similar-recordings` algorithms (`days_9000` -> `days_7500` -> `top_n_listeners_1000` -> `days_180`) with live `[autoplay] seed=... source=...` logs.
- Forced untrusted autoplay YT Mix candidates through `find_best_match()` so fan re-upload channels are replaced with official audio, and bumped retry window to 6 candidates.

## v1.2.5 - 2026-12-23
- Preserved `STUDIO QUEUE FINISHED` card for its 180s window when the bot leaves/drops VC (`on_voice_state_update`), preventing instant `<1s` card deletion before users can click `Auto`/`Replay`.
- Replaced stale `self._last_activity` fallback with `now` when initializing `_idle_since`, guarded `_empty_channel_grace`'s `vc=None` branch with `always_on_247` + full `timeout_s`, and added `reason=` logging to `disconnect()`/`stop()` and `on_queue_finished`.

## v1.2.4 - 2026-12-23
- Fixed self-cancellation bug in `MusicPlayer.disconnect()` and `LavalinkPlayer.disconnect()` where `_empty_channel_grace`, `_idle_check`, and `_sleep_task` cancelled `asyncio.current_task()`, causing 6-hour empty VC hangs and skipped cleanup.
- Fixed orphaned `STUDIO QUEUE FINISHED` cards when `vc is None` in `_idle_check()`, added 15s missed-`VOICE_STATE_UPDATE` watchdog sweep (respecting `always_on_247` and `idle_timeout` from DB), added 5s HTTP timeouts on VC status clear / disconnect / message delete, and prevented zombie player creation in `on_voice_state_update` / `on_message`.
- Fixed auto-pause banner flatline swap, autoplay abort when `vc` is gone, duplicate cooldown checks breaking `/refetch`, `/export`, and `/import`, and mobile `[Leave]` button wrap on `QueueFinishedLayout`.
- Replaced regional/cookie-biased YT `RDAMVM` autoplay priority with global ListenBrainz Labs `similar-recordings` (`mlhd-similar-recordings` fallback) -> popularity-ranked Deezer Artist Radio (persistent HTTP session, no blind shuffle) -> iTunes genre -> cookieless YT mix last resort.


## v1.2.3 - 2026-12-22
- Blocked unrequested Akustik/Acoustic/Acústico/Unplugged/Stripped/Lo-Fi/Live/Remix variants (including Turkish İ normalization), bumped MATCHER_VERSION=7, and expanded plain-text search pool to ytsearch8.



## v1.2.2 - 2026-12-22
- Added SSRF URL filtering (is_safe_public_url) blocking IMDS/loopback/private/Tailscale URLs.
- Added sliding per-user/per-guild cooldowns and MAX_CUSTOM_THEMES cap.
- Added missing DJ/same-VC guards on /volume, /dsp, /refetch, /sleep, /import, plus request_channel parity on /import & /playliked.
- Added ALLOWED_GUILD_IDS whitelist for private multi-server public mode, multi-node LAVALINK_NODES failover, YT_PROXY, per-loop resolve semaphore, native public-mode player eviction, default Lavalink password warning, and non-root Dockerfile user.

## v1.2.1 - 2026-12-22
- Fixed leftover utils.universal_links import in Lavalink playback path (migrated fully to uni_music_links).

## v1.2.0 - 2026-12-21
- Modularized core architecture to depend directly on PyPI packages uni-music-links[amazon]>=0.1.0 and cv2-audio-deck>=0.1.0.
- Eliminated ~1,100 lines of duplicated resolver, UI, and Pillow asset-generation code.

## v1.1.12 - 2026-12-21
- Fixed Lavalink pause timestamp drift (snapshots authoritative vc.position on pause).
- Fixed mobile Live Lyrics [LI...] button truncation and wrapped LIVE LYRICS header.

## v1.1.11 - 2026-12-21
- Fixed Skip with Auto off (QueueFinishedLayout requested paused PNG while on_queue_finished attached playing GIF, causing Discord 400).
- Added banner swap on track transitions and Auto/Replay from Queue Finished, plus regression test.

## v1.1.10 - 2026-12-21
- Restored static paused flatline banner PNG in Zero-CDN mode (swapped in place only on Pause/Resume/Queue Finished).
- Fixed mobile Row 1 'Au...' truncation (icon-only Shuffle button).
- Added Lavalink remoteCipher (yt-cipher) + optional selfhost-cipher sidecar, unrequested REMIX guard in plain-text search, persistent _RADIO_SESSION, forced flat yt-dlp in lavalink mode (~1s faster /play), and clean HTTP session shutdown.

## v1.1.9 - 2026-12-21
- Added missing MusicCog._guild_color() (fixes AttributeError in /play and /grab).
- Removed run_coroutine_threadsafe().result() deadlock in utils/config.py (non-blocking RAM cache lookup).
- Fixed remaining cyan leaks in TrackAddedLayout._on_play_now, LikeReceiptLayout, StudioPlayerLayout idle/shuffle/lyrics/logs, StudioQueueLayout eq_live, LikedSongLayout empty/play-all, LyricsLayout eq_live/loading/unavailable cards, /grab DM, _seek_card, and playliked.

## v1.1.8 - 2026-12-20
- Propagated guild accent color to TrackAddedLayout (remove/bump) and /grab DM card.
- Hardened _send_v2 layout recoloring.

## v1.1.7 - 2026-12-20
- Eliminated all cyan emoji leaks on custom-themed servers via get_guild_themed_icon.
- Made mobile Lyrics button icon-only [🎤] to permanently eliminate [≡ Queue] truncation.

## v1.1.6 - 2026-12-20
- Blocked ClsQ & fan re-upload channels; prioritized official artist/OST uploads (MATCHER_VERSION=5).
- Fixed server accent color on all play cards (resolving stream, track added, playlist loaded).
- Shortened mobile Lyrics button to 'Lyric' to prevent truncation.

## v1.1.5 - 2026-12-20
- Fixed cogs/lyrics.py & cogs/telemetry.py argument order; excluded assets/guilds from Git.
- Full per-guild custom hex theming (/config accent_color generates & uploads matching eq, knob, loading icons, banner & command cards).

## v1.1.4 - 2026-12-20
- Applied /config accent_color globally across /stats, /ping, /help, /lyrics, /logs, and command cards.
- Added universal monochrome eq_mono & knob_mono icons so custom guild colors never clash with cyan emojis.
- Polished /stats labels (removed duplicate arch, double brand name, and private host terms).

## v1.1.3 - 2026-12-20
- Per-guild dynamic animated equalizer banner generation on /config accent_color.
- Bumped MATCHER_VERSION=4, blocked caching raw .m3u8 streams, and tightened mobile Row 1 ('Mix') label.

## v1.1.2 - 2026-12-20
- Fixed Lavalink flat metadata bypass (no local yt-dlp format error or slowed SoundCloud hijack).
- Fixed loadFailed premature-retry loop, mobile QueueFinished button label ('Auto'), Dockerfile curl -4 timeouts, and added Lavalink OAuth2/poToken env support.

## v1.1.1 - 2026-12-20
- Fixed Wavelink v3.5+ / VoiceClient polymorphic parity across play_now, skip, prev, /ping, /stats, and replaced track-end events.

## v1.1.0 - 2026-12-20
- Wired /config live into player & UI (accent_color, default_volume, default_dsp, always_on_247, sponsorblock, dj_role, request_channel).
- Added centralized DJ role / same-VC / requester guards (utils/permissions.py).
- Added /import command for SoundDeck .json, .m3u8, and .txt tracklists.
- Added SponsorBlock v4 REST integration for Lavalink v4.3.0.
- Expanded pytest unit tests for permissions, import parsing, and guild_settings.

## v1.0.0 - 2026-12-20
- Initial AGPL-3.0-only open-source release.
- Unified BOT_MODE (single, fleet, public) and AUDIO_BACKEND (native, lavalink).
- Zero-CDN asset generator, local Application Emoji auto-upload, and attachment:// banners.
- Lavalink v4.3.0 (DAVE), Wavelink v3.5.2+, youtube-plugin 1.18.2, LavaSrc 4.8.3, SponsorBlock 3.0.1.
- Universal links (Spotify, Amazon Music /embed/, Apple, Deezer, JioSaavn, Gaana, Wynk, Tidal, YT playlists).
- Strict official scorer (MATCHER_VERSION=3), Components V2 UI, /config, /sleep, /wrapped, /export, /refetch, synced lyrics.
