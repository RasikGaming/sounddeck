<p align="center"><img src="docs/banner.png" width="100%" alt="SoundDeck Banner" /></p>

# SoundDeck

**Studio-grade, open-source Discord music engine** with a unified Components V2 hardware deck, dual **Native FFmpeg / Lavalink v4.3+ (DAVE E2EE)** backends, **zero-CDN local icon & animated banner generation**, universal multi-platform link resolution, and **zero paywalls or vote locks**.

[![Release](https://img.shields.io/github/v/release/RasikGaming/sounddeck?cacheSeconds=300)](https://github.com/RasikGaming/sounddeck/releases/latest)
[![SoundDeck CI](https://github.com/RasikGaming/sounddeck/actions/workflows/ci.yml/badge.svg)](https://github.com/RasikGaming/sounddeck/actions/workflows/ci.yml)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL%20v3-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](pyproject.toml)
[![Lavalink v4.3+](https://img.shields.io/badge/Lavalink-v4.3%2B%20DAVE-red.svg)](lavalink/application.yml)

<p align="center"><img src="docs/demo.gif" width="380" alt="SoundDeck Demo" /></p>

## Gallery
| `/config` (Per-Guild Themes) | `/stats` & `/help` | `/logs` & `/grab` DM |
| :---: | :---: | :---: |
| <img src="docs/config-cyan.png" width="250" /> <img src="docs/config-emerald.png" width="250" /> | <img src="docs/stats.png" width="250" /> <img src="docs/help.png" width="250" /> | <img src="docs/logs.png" width="250" /> <img src="docs/grab.png" width="250" /> |

## Why SoundDeck?

| Mode (`BOT_MODE`) | Default Backend | Designed For |
| :--- | :--- | :--- |
| **`single`** | `native` (`FFmpeg` + `davey`) | 1 bot locked to 1 server - zero Java, instant guild slash sync |
| **`fleet`** | `native` (`FFmpeg` + `davey`) | Up to 10 branded bots sharing 1 process, DB & Top-100 NVMe Vault |
| **`public`** | **`lavalink`** (**v4.3.0 + Wavelink 3.5+ (youtube-plugin 1.18.2 + SponsorBlock 3.0.1)**) | Unlimited servers - AutoSharded, DAVE E2EE, SponsorBlock, 60s resume |

## Powered by Open Ecosystem Packages
- **[`uni-music-links`](https://pypi.org/project/uni-music-links/)** (`MIT`) — Zero-key async music link resolver [![PyPI](https://img.shields.io/pypi/v/uni-music-links.svg?cacheSeconds=300)](https://pypi.org/project/uni-music-links/)
- **[`cv2-audio-deck`](https://pypi.org/project/cv2-audio-deck/)** (`MIT`) — Components V2 music deck UI kit & Zero-CDN asset generator [![PyPI](https://img.shields.io/pypi/v/cv2-audio-deck.svg?cacheSeconds=300)](https://pypi.org/project/cv2-audio-deck/)

## Core Features
- **Universal Links:** Spotify (tracks, albums, playlists & shortlinks), **Amazon Music `/embed/`**, Apple Music, Deezer, JioSaavn, Gaana, Wynk, Tidal, SoundCloud & YouTube Playlists.
- **Strict Official Scorer (`MATCHER_VERSION=7`):** Eliminates fake VEVO impersonators, `(UnOfficial)` edits, lyric re-uploaders, slowed/8D spinoffs, and compilations. Use `/refetch` anytime to force-replace a track.
- **Smart Autoplay & Seed Recovery:** Uses **Deezer Artist Radio + ReccoBeats** audio-feature mood re-ranking (with popularity tie-break, `instrumentalness` + `valence` weighting, optional `LASTFM_API_KEY`, and YouTube Content-ID/description credit recovery so fan edits/AMVs seed from the real song).
- **Transparent Audio Engine:** Non-pumping `alimiter` DSP mastering rack (7 presets), persistent Top-100 NVMe vault (`600 MB` LFU+LRU), and automatic 180s empty-VC / Queue Finished cleanup with missed-event watchdog.
- **Zero-CDN Custom Themes:** Run `python scripts/generate_assets.py --color "#00E5FF" --theme mytheme` to generate animated 46-bar equalizer GIFs + 30 icons locally (including monochrome themes & paused flatline PNG). SoundDeck auto-uploads emojis directly to Discord on startup (no domain, no CDN, no manual drag-and-drop).
- **Components V2 Studio Deck:** Live animated EQ, glowing theme scrub knob, 7-preset real-time DSP rack, per-user Like Vault counter + private receipt, interactive paginated Queue with Jump-To dropdown, and 1-click **Live Time-Synced Karaoke Lyrics**.
- **Extras:** `/config` per-guild settings, `/sleep` volume fade-out timer, `/wrapped` top artists & hours, `/export` queue/likes JSON, `/join`, `/logs`, `/help`, plus optional PostgreSQL via `DATABASE_URL`.

## Quickstart

### Option 1 - Interactive Wizard (Native Mode)
~~~bash
pip install -r requirements.txt
python setup.py
python main.py
~~~

### Option 2 - Docker Compose (Native or Lavalink v4.3.0)
~~~bash
cp .env.example .env
docker compose up -d --build
docker compose --profile lavalink up -d --build
~~~

To use PostgreSQL instead of SQLite, see [PostgreSQL setup and backups](docs/postgresql.md).

### Option 3 - Pelican / Pterodactyl Panel
Import `pelican-egg-sounddeck.json` and upload the repo into `/home/container`.

### Use a custom color without a CDN

After installing the dependencies, run this from the repository root.
Quote the color so the shell passes the leading `#`.

```sh
python scripts/generate_assets.py --color "#FF8040" --theme apricot
```

Set these values in your local `.env` for the first bot. Leave
`ASSET_BASE_URL` empty so startup uses local files.

```dotenv
BOT_1_COLOR=0xFF8040
BOT_1_ASSET_THEME=apricot
ASSET_BASE_URL=
```

1. Check for `assets/eq-apricot.gif` and `assets/paused-apricot.png`.
   If they are missing, check the working directory and theme name.
2. Restart the bot. Look for `Icons active via cv2-audio-deck: 30`
   in the startup log and verify the Application Emojis in the Discord
   Developer Portal. If the count differs, check for `Emoji sync warning`
   and confirm the bot slot uses the same theme as the generator.
3. To change the accent while running, use `/config accent_color:#FF8040`.
   This changes the global accent, including the banner and three dynamic
   icons. The saved accent takes precedence over `BOT_1_COLOR` at startup.

## Scaling & Private Multi-Server Tips
- **One Bot, Multiple Private Servers (No Verification Needed):** Set `BOT_MODE=public`, toggle **Public Bot = OFF** in Discord Developer Portal, and list your servers in `ALLOWED_GUILD_IDS=id1,id2,id3`.
- **Avoiding YouTube `429` on True Public Hosts:** Configure multi-node `LAVALINK_NODES` JSON failover, enable IPv6 `/64` `ratelimit.ipBlocks` in `lavalink/application.yml`, run the `--profile selfhost-cipher` `yt-cipher` sidecar ([setup guide](docs/lavalink.md)), or set `YT_PROXY`.

## Public Beta & Bug Testing
SoundDeck is in active open-source beta (**`v1.2.x`** on the road to **`v2.0.0`**). Self-hosters and developers are welcome to test `single` / `fleet` / `public` deployments on `native` or `lavalink` backends and report bugs via **[GitHub Issues](https://github.com/RasikGaming/sounddeck/issues/new?template=bug_report.yml)** (include `BOT_MODE`, `AUDIO_BACKEND`, version tag, and scrubbed logs).
> Note: Public Odesli (`api.song.link`) access was deprecated in Jul 2026; SoundDeck resolves links directly via `uni-music-links` + official matching.

## Security & Legal
Never commit `.env`, `cookies.txt`, `likes.db`, or `audio_vault/`. See [PRIVACY.md](PRIVACY.md), [TERMS.md](TERMS.md), and [TRADEMARK.md](TRADEMARK.md).

## License
Licensed under **[AGPL-3.0-only](LICENSE)** - 100% OSI-approved open source while preventing closed-source paid forks.
