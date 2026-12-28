# Lavalink with a self-hosted yt-cipher

This setup runs three containers with Docker Compose:

| Container | Job |
|---|---|
| `sounddeck` | The bot |
| `sounddeck-lavalink` | Loads and streams the audio (Lavalink 4.3.0) |
| `sounddeck-yt-cipher` | Solves YouTube signatures for Lavalink, instead of the public `cipher.kikkia.dev` server |

Lavalink and yt-cipher have no published ports. Only containers in the same Compose network can reach them. Keep it that way.

## 1. Prepare the files

~~~bash
cp .env.example .env
touch cookies.txt
~~~

`cookies.txt` can stay empty, but the file must exist. If it is missing, Docker creates a folder with that name.

## 2. Set the variables

Create a password for Lavalink:

~~~bash
openssl rand -hex 24
~~~

Then set these in `.env`:

```env
AUDIO_BACKEND=lavalink
LAVALINK_URI=http://lavalink:2333
LAVALINK_PASSWORD=paste-the-password-here
YT_CIPHER_URL=http://yt-cipher:8001/

BOT_1_TOKEN=your-bot-token
BOT_1_GUILD_ID=your-server-id
```

- `YT_CIPHER_URL` is not in `.env.example`, so add it. Without it, Lavalink uses the public server even when your own container is running.
- `LAVALINK_PASSWORD` is used by both the bot and Lavalink. If you keep the default, the bot prints a security warning at startup.
- `BOT_1_GUILD_ID` is needed in `single` and `fleet` mode.
- Leave `LAVALINK_NODES` empty. If it has a value, it replaces `LAVALINK_URI` and `LAVALINK_PASSWORD`.
- **Don't set `YT_CIPHER_PASSWORD`.** It makes yt-cipher ask for a password, but `lavalink/application.yml` does not send one, so its requests would be rejected.

Never commit `.env` or `cookies.txt`, and don't paste them into issues.

## 3. Start

~~~bash
docker compose --profile lavalink --profile selfhost-cipher up -d --build
~~~

Use both profiles in later commands too, such as `down`. Otherwise Compose leaves the other two containers out.

## 4. Check

All three containers should be running:

~~~bash
docker compose --profile lavalink --profile selfhost-cipher ps
~~~

Lavalink should answer with its version:

~~~bash
docker compose exec sounddeck sh -c 'curl -fsS -H "Authorization: $LAVALINK_PASSWORD" http://lavalink:2333/version'
~~~

yt-cipher has no documented health page. Any HTTP status code from this command, even `404`, means that it can be reached:

~~~bash
docker compose exec sounddeck curl -sS -o /dev/null -w '%{http_code}\n' http://yt-cipher:8001/
~~~

The bot should have connected to Lavalink:

~~~bash
docker compose logs sounddeck | grep lavalink
~~~

Look for `[lavalink] Connected 1 node(s)`. Then play a YouTube track in a voice channel. That is the only check that covers the whole path.

## Problems

| What you see | Try this |
|---|---|
| `[lavalink] Connection warning` in the bot log | Lavalink may still be starting. Run `docker compose restart sounddeck` after a minute |
| The version check fails with `401` | The containers have different passwords. Run the start command again after you change `.env` |
| The version check can't connect | Read `docker compose --profile lavalink logs lavalink` |
| Other sources play, but YouTube does not | Check `YT_CIPHER_URL`, then read the `lavalink` and `yt-cipher` logs |

To change the password later, edit `.env` and run the start command again. `restart` alone does not read `.env` again.
