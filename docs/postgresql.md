# PostgreSQL setup and backups

SoundDeck stores likes, play history and server settings in SQLite (`likes.db`) by default. It uses PostgreSQL when `DATABASE_URL` points to one.

SoundDeck does not copy existing SQLite data to PostgreSQL. You start with empty tables.

## 1. Create the database

You need a running PostgreSQL server. In `psql`, as an administrator:

```sql
CREATE ROLE sounddeck LOGIN PASSWORD 'choose-a-strong-password';
CREATE DATABASE sounddeck OWNER sounddeck;
```

## 2. Install the driver

~~~bash
pip install -r requirements-postgres.txt
~~~

**Don't skip this step.** Without the driver, SoundDeck uses SQLite and shows no warning.

### With Docker Compose

The Docker image does not include the driver. Add these lines to the `Dockerfile`, after the `RUN pip install` line:

```dockerfile
COPY requirements-postgres.txt .
RUN pip install --no-cache-dir -r requirements-postgres.txt
```

## 3. Set `DATABASE_URL`

In `.env`:

```env
DATABASE_URL=postgresql://sounddeck:choose-a-strong-password@localhost:5432/sounddeck
```

- The address must start with `postgresql://` or `postgres://`. With anything else, such as `postgresql+asyncpg://`, SoundDeck uses SQLite.
- Encode special characters in the password. For example, `@` becomes `%40` and `/` becomes `%2F`.
- In Docker, `localhost` is the SoundDeck container itself. Use the host name of your database server.

Never commit `.env`.

## 4. Start and check

Start SoundDeck with `python main.py`, or with Docker:

~~~bash
docker compose up -d --build
~~~

It creates its tables at startup. List them:

~~~bash
psql "postgresql://sounddeck@localhost:5432/sounddeck" -c '\dt'
~~~

You should see `likes`, `play_logs` and `guild_settings`.

| What you see | Cause | Fix |
|---|---|---|
| No tables, and the bot works | SoundDeck is using SQLite | Install the driver and check the start of `DATABASE_URL` |
| The bot stops at startup with a connection error | The server can't be reached, or the login is wrong | Test the same address with `psql` |

## 5. Back up

`pg_dump` asks for the password. It must be the same version as the server or newer.

~~~bash
pg_dump -h localhost -U sounddeck -d sounddeck --format=custom --file="sounddeck-$(date +%F).dump"
~~~

You can do this while the bot is running. The file has user IDs and listening history, so keep it private and don't commit it.

## 6. Restore

Stop the bot first. **This replaces the current SoundDeck data in the database.**

~~~bash
pg_restore -h localhost -U sounddeck -d sounddeck --clean --if-exists --no-owner sounddeck-2026-01-31.dump
~~~

Start the bot again afterwards. Try a restore on a separate database now and then, so that you know your backups work.
