# End-to-end browser tests

Drive the real UI with Playwright.

```bash
pip install playwright && playwright install chromium
# with the stack running (docker compose up) and your admin credentials from .env:
BASE_URL=http://localhost:3000 ADMIN_EMAIL=you@example.com ADMIN_PASSWORD=... python e2e/phase3_flow.py
```

`phase3_flow.py` covers: admin assigns an exam, a student is forced to change the temporary password, takes the
exam (timer, autosave, reload and resume), submits, sees no score, cannot reach admin pages, and the admin sees the
submission. For it to work offline use `AI_PROVIDER=fake` in `.env`. Set `DB_PATH` to a local SQLite file to also test
the automatic submission when time runs out.
