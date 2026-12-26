# LJP Exam Platform

AI-generated custom exams from your own study material. Admin uploads material and publishes exams; students take them; **only admins can see results**.

Status: **Phase 3 complete** (assign exams, student attempts). Next: Phase 4 (proctoring), Phase 5 (grading + admin results).

## Run locally (Docker Desktop)

```bash
cp .env.example .env        # then edit .env: set real passwords and SECRET_KEY
docker compose up --build
```

- App: http://localhost:3000  (log in with ADMIN_EMAIL / ADMIN_PASSWORD from `.env`)
- API docs: http://localhost:8000/docs

Generate a secret key: `python -c "import secrets; print(secrets.token_urlsafe(48))"`

## Phase 3: assigning and taking exams

- **Admin** publishes an exam, then assigns it to batches, individual emails or all students, with an optional open/close time.
- **Student** sees assigned exams, starts one, answers with a live timer, and submits. Answers autosave every couple of seconds and the student can resume after a refresh or dropped connection.
- The **server** owns the clock: the deadline is fixed when the student starts, a 15 second grace period accepts the last autosave, and anything later is rejected. Abandoned attempts are submitted automatically by a periodic job.
- Each student gets their own shuffled question order (inside each section) and shuffled MCQ options.
- **Students never receive correct answers, explanations or scores**; those fields do not exist in the student API. Only admins see results (grading and the results screen arrive in Phase 5).
- One attempt per student. An exam with attempts cannot be unpublished or deleted.

## Phase 2: how exam generation works

1. **Admin > Materials**: upload PDF, DOCX, PPTX, TXT/MD or an image (or paste text). A background worker extracts and chunks the text. Scanned PDFs are not supported yet (upload page images instead).
2. **Admin > Exams > Create exam**: pick materials, optional focus topics, how many of each question type (MCQ, True/False, Short, Long), marks, difficulty mix, duration, negative marking and proctoring mode.
3. Gemini writes the questions from your material only. Each question is validated, de-duplicated, and its quoted source is checked against the material; questions whose source cannot be found are flagged "source not verified".
4. **Review**: edit, delete, regenerate or add questions, then **Publish**. Published exams are locked (unpublish to edit).

Small materials are sent to Gemini whole. Very large ones (over about 200k characters) are cut down: by similarity to your focus topics (using embeddings) or evenly sampled.

### Check your Gemini setup

Model names change often. After putting your key in `.env`, run:

```bash
docker compose run --rm api python -m app.ai.check
```

If it says the model was not found, set `GEMINI_MODEL` (and `GEMINI_EMBEDDING_MODEL`) in `.env` to a current name from https://ai.google.dev/gemini-api/docs/models. `AI_PROVIDER=fake` runs everything offline with dummy questions.

## Phase 1 features

- Admin and student roles, enforced on the server (role is read from the database, not from the token)
- Admin creates students one by one or via CSV (`email`, `full_name`; optional `batch`, `password`)
- Temporary passwords are shown once; students must change them at first login
- Batches, search, pagination, deactivate/reactivate, password reset
- HttpOnly cookie sessions, bcrypt hashing, login lockout after 5 failed attempts

## Tests

```bash
cd backend
pip install -r requirements-dev.txt
pytest                                   # fast, uses in-memory SQLite
TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost/testdb pytest   # same suite on PostgreSQL
```

Browser tests: see `e2e/README.md`.

## Known limits (planned for Phase 6 hardening)

- Login lockout is per API worker (in memory); will move to Redis.
- No HTTPS yet: set `COOKIE_SECURE=true` once served over HTTPS.

## Proctoring (Phase 4)

Per exam: Off / Basic / Strict, plus `max_violations` (default 5, 0 = never auto-submit).
- Counted: tab hidden, window blur, fullscreen exit, camera lost, no face, multiple faces (bursts within 2 s count once).
- Logged only: copy, paste, cut, right-click.
- Strict needs camera consent; snapshots are admin-only and purged after 30 days (`purge_snapshots` task). Migration `0005`.
- Limits: browsers cannot block DevTools; face detection works only where `FaceDetector` exists (Chromium).
- Browser test: `BASE_URL=... ADMIN_EMAIL=... ADMIN_PASSWORD=... python e2e/phase4_flow.py` (see `e2e/README.md`).

## Load test and hardening (Phase 6, in progress)

- `loadtest/load.py`: N students log in, start, autosave and submit one exam. Run from `backend/` against a running API:
  `BASE_URL=http://localhost:8000 ADMIN_EMAIL=... ADMIN_PASSWORD=... python ../loadtest/load.py --students 500 --ramp 30`
- Login lockout is shared through Redis when `JOB_MODE=celery` (falls back to per-process memory if Redis is down).
- DB pool is per API worker: `DB_POOL_SIZE` + `DB_MAX_OVERFLOW` (default 10+10). Keep workers x (pool+overflow) below Postgres `max_connections` (compose sets 300).
- Result on a 4-core VM that also ran the load generator and Postgres: 300 students clean (0 errors); 500 did not finish. Re-run on the real machine, and let students log in a few minutes before the exam starts.

## AI viva (Phase 7)

Admin: **Create exam -> Type: AI viva**. Pick materials, how many conceptual and practical questions, and how many follow-ups the AI may ask per question (0-3). The AI generates the main questions plus private *key points* from your material; you review/edit them like any exam, then publish and assign.

Student: an AI examiner asks one question at a time (typed answers). After a vague answer it may ask a follow-up (never revealing the key points). Every question, follow-up and answer is stored (`viva_turns`, migration `0006`).

Grading: when the viva ends (finish, timeout or proctoring auto-end) a background job (`grade_viva`) grades each question against the key points. The admin sees the full conversation, marks and feedback, can edit any mark (overrides the AI), and can re-run AI grading (pending only, or all). Students never see scores, key points or feedback.

Safety: student text is fenced as untrusted data in prompts; AI marks are clamped to 0..marks; follow-ups are capped by the server (count and length); an AI failure never blocks the viva (it moves on) and leaves grading "partial" for retry. AI grading is advisory: review before publishing results to anyone.

Browser test: `python e2e/phase7_viva_flow.py` (see `e2e/README.md`).

### Voice answers (Phase 7b)

Students can press "Answer by voice": the browser records (max 2 min), the server sends the audio to Gemini for transcription (`AI_PROVIDER=gemini`; NVIDIA/fake-less setups fall back to typing), and the text is put in the answer box for the student to check and edit before sending. Audio is **not stored**; only the final text is, tagged `voice` (migration `0007`; the admin transcript shows "Student (voice)"). "Read questions aloud" uses the browser's speech synthesis. Admin can turn voice off per viva. The microphone needs HTTPS (or localhost) like the camera does.

Without a Gemini key (e.g. `AI_PROVIDER=nvidia`) the page switches to the browser's own speech recognition (Chrome/Edge; `voice_engine=browser`): the browser converts speech to text live (Chrome sends the audio to its vendor's speech service) and the student edits and sends it the same way. Safari/Firefox users simply type. `e2e/phase7_browser_voice.py` checks the UI wiring with a fake recogniser.
