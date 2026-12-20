# Contributing to SoundDeck
1. Fork & clone (Python 3.11+).
2. Install: pip install -r requirements.txt pytest pytest-asyncio ruff
3. Verify: python3 -m py_compile main.py setup.py scripts/*.py cogs/*.py utils/*.py && ruff check . && pytest -v
4. Never commit .env, cookies.txt, tokens, or DB files. Contributions are AGPL-3.0-only.
