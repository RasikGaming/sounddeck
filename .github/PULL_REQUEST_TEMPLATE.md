## Summary
-

## Checklist
- [ ] `python -m py_compile main.py setup.py scripts/*.py cogs/*.py utils/*.py tests/*.py` passes
- [ ] `ruff check --select E9,F4,F63,F7,F82 .` passes
- [ ] `python -m pytest -v` passes
- [ ] No `.env`, `cookies.txt`, tokens, DB files, or personal guild IDs included
