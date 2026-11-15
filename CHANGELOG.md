# Changelog

Release notes, newest first. The release workflow copies the section of a version into its GitHub
release, so write it for the people who deploy the app.

## [Unreleased]

### Models, test split and documents

- **The sample models are the ones the project runs.** A new development database gets
  `gemma-4-E4B (vLLM)` as live model 1 (port 8001) and `Qwen3.5-4B base (vLLM)` as live model 2 (now
  port 8002), both prompt only. The "Qwen3.5-4B + LoRA" row is gone: no adapter has been trained yet.
  An existing database keeps its model rows.
- **The locked test split ships with the app** (`backend/app/seed_data/test.jsonl`). Batches no longer
  download it from Hugging Face, and a file whose SHA-256 is not the locked one is refused. The
  `DATA_DIR` setting is gone.
- **New documents:** `docs/mvp-update.md` (what works, what does not yet, what is next),
  `docs/statistics.md` with the per-ticket results in `docs/results/test-batches.jsonl`, and
  `docs/failure-modes.md`. The README gained sample inputs, a results section and a complete disclosure
  table, and says plainly that no model has been fine-tuned yet.
- **`docs/mvp-result.md` and `docs/mvp-result.pdf`:** the test result of the system as submitted, for
  both models, with what is next: people or an AI judge finish the test, Qwen3.5-4B is trained, and all results are
  compared with Claude Sonnet 5.5.

### Live updates

- **Pages update by themselves.** When a ticket arrives (Telegram, a batch) or anything changes (triage
  finished, routed, assigned, approved, a user or a setting edited by someone else), the queues, the open
  ticket, the sidebar counters and the dashboard show it within about two seconds. The **Refresh** buttons
  are gone; a **Live** badge takes their place.
- The browser keeps one event stream open (`GET /api/events`, Server-Sent Events). It carries only the
  names of what changed and ticket ids, never ticket content. While it is down (the badge says
  *Reconnecting…*) the pages check for changes every 15 to 30 seconds, as before.
- **Behind your own reverse proxy**, do not buffer `/api/events`. The response says so to nginx
  (`X-Accel-Buffering: no`); other proxies may need their buffering turned off for this path. A stream
  that gets no data falls back to the periodic check by itself.

### Ticket assignment

- **Routed tickets are handed out automatically.** A ticket the model routes to a team goes straight to
  the member of that team with the fewest open tickets, so nobody has to press *Assign to me*. When an
  agent routes a ticket, the team member gets it; when a team member sends one back, it is unassigned
  again for the agents.
- **An open ticket is locked to the person who has it.** Others in the team still see it in the queue,
  with a lock and the holder's name, but cannot open or change it until it is finished or released.
  *Take over* is gone. An escalated ticket without an assignee becomes yours the moment you open it.
- **Release** hands a ticket back: a routed ticket goes to another member of the team. An admin can
  release a ticket whose holder is away. Admins can still look at and act on every ticket.
- **On upgrade**, routed tickets nobody holds are handed out to the team members at the next start.
  Deactivating a member, or moving them to another team, passes their open tickets to the rest of the team.

### AI team member

- **A model can review a batch like a team member.** Choose a reviewer model when you start a batch,
  or press **Review with AI** on a finished batch. For each routed ticket it reads the customer's
  message and the draft, sends the draft as it is or corrects it, and approves
  (`backend/app/prompts/review_v1.txt`). Escalated tickets still go to the agents.
- **The batch counts how many drafts needed an edit**: edited out of reviewed, sent as is, the mean
  edit size and small / medium / large edits, plus the reviewer's own token cost. The batches list has
  an *AI edits* column and the model comparison an *AI edits* column, so models can be compared.
- People's numbers (*Human review*) leave the AI team member's replies out.
- Only batch test tickets are reviewed: the AI team member never answers a real customer. A ticket it
  cannot review goes to a person in the team.

### Triage prompt

- **New default system prompt, `triage_v5`: the department itself answers.** The draft reply now comes
  from the team that owns the ticket ("وياك قسم الحوالات", "راح نراجع العملية") instead of a front desk
  that passes it on. The classification rules are those of `triage_v4`, which moved to `docs/prompts/`.
  On the validation split it scores like `triage_v4`; its test result is in `docs/mvp-result.md`.
- **The answer format no longer depends on the prompt.** Code adds one line to every system prompt
  (*write the JSON on a single line*). Without it, a prompt with no compact example made the model
  pretty-print the JSON and never close it: 20 of 100 validation tickets failed with `triage_v5`.
- **An existing database keeps its saved prompt.** To switch, paste
  `backend/app/prompts/triage_v5.txt` into **Admin → Settings → system prompt**.
- **New default system prompt, `triage_v4`** (`backend/app/prompts/triage_v4.txt`). It defines every
  category, field and flag, so a model that was not fine-tuned can follow it. With the first prompt,
  Qwen3.5-4B without an adapter routed 0 of 200 test tickets; a full rewrite (`triage_v3`) brought it
  to 151 and from 75.5% to 91.5% category accuracy. The story is in `docs/failure-case-mixed-issue.md`.
- **Better draft replies.** `triage_v4` is a third shorter than `triage_v3` and describes the reply
  instead of prescribing it. On gemma-4-E4B the drafts now answer `السلام عليكم` with `وعليكم السلام`
  (41 of 42, before 0), no longer all start with the same words, and ask for the transaction number
  only when the customer gave none (1 of 48, before 27 of 52). 164 of 200 test tickets are routed.
- **An existing database keeps its saved prompt.** To switch, paste the file into
  **Admin → Settings → system prompt** and set the version to `triage_v4`.
- The prompt is about 1,400 tokens instead of about 190. Serve vLLM with `--max-model-len 4096` or
  more.

### Batches

- **A batch survives a restart.** When the server stops while a batch is running, the batch continues
  at the next start with the tickets it has not answered yet, instead of ending as *failed*. If its
  model cannot run any more (disabled, not reachable, key missing), the batch is closed as failed
  with that reason.

### Running without Docker

- **`start.bat -Production` runs the app in production mode without Docker**: the backend with
  `APP_ENV=production` (no demo logins, no sample models, no API docs) and a built frontend
  (`next build`, then `next start`). The README has the matching seed command.
- **`start.bat` and `stop.bat` (Windows)** run the backend and the frontend in the background, so the
  app keeps running after the terminal window is closed. Logs go to `.run\`.

### Models

- **API keys are typed in the app.** Paste a model's key into the form in **Admin → Models** instead of
  setting an environment variable. The key is stored encrypted (with a key derived from `JWT_SECRET`),
  is never sent back to the browser (the card shows its last 4 characters), and can be replaced or
  removed when editing the model.
- **Keys already in the environment keep working**: a model with no saved key still reads
  `ANTHROPIC_API_KEY`, `GROQ_API_KEY`, … as before. Nothing to change on upgrade.
- **Changing `JWT_SECRET` makes saved keys unreadable.** The model then shows *Key missing*; enter the
  key again.

### Telegram bot

- **A QR code for the bot.** Once a bot token is saved, **Admin → Settings → Telegram bot** shows a QR
  code that opens the bot's chat (`t.me/<bot>`), with *Copy link* and a 1024 px PNG download for posters
  and receipts. It warns when *Receive messages* is off, since messages sent then do not become tickets.
- **Every Telegram message is a new ticket.** A message sent while the customer still has an open ticket
  used to be added to that ticket as a follow-up, so a second problem got the first one's category and
  team. Now each message is triaged, routed and answered on its own, with its own ticket number.
  Follow-ups already stored on older tickets stay where they are.
- **An empty Review queue says where a source's tickets are.** With *Real customers (Telegram)* or a
  batch selected and nothing escalated, the queue used to say *No tickets match these filters*, as if
  the tickets were missing. It now says how many tickets the source has and where they are (with the
  teams, answered, waiting for triage), with a button that opens them in **All tickets**.

## [1.0.0] - 2026-11-14

First packaged release: the app ships as one Docker image, published to GitHub Packages.

### Docker

- **One image** (`ghcr.io/murtadha-lap/zain-support-pipeline`) with the Next.js UI and the FastAPI backend.
  Only the UI port (3000) is published; it proxies `/api/*` to the backend inside the container.
  The processes run as an unprivileged user.
- **Multi-stage build** with separate dependency layers, so a rebuild after a code change reuses the
  installed Node and Python packages.
- **PostgreSQL 16** is the production database (`docker-compose.yml`). The database port is not published.
- **One env file**, `.env.docker` (template: `.env.docker.example`), configures both containers.
- **Seed for a new database**: the 7 departments, the 9 routing rules, the triage prompt, 3 users
  (admin, agent, Transfers team member) and 200 example tickets waiting for triage.
  No model, no Telegram bot token and no other setting is seeded.

### Sign-in security

- Sessions are now server-side: signing out, deactivating a user or changing a password ends the
  session at once. Tokens last 12 hours without activity (renewed while working), 7 days at most.
  **Everyone is signed out once by this upgrade.**
- No built-in signing secret any more. A random one is created on first start; production refuses a
  short or placeholder `JWT_SECRET`.
- Five wrong passwords lock an account for 15 minutes; sign-in attempts per address are limited.
- Production never uses the published demo passwords: the 3 seeded users get the passwords from
  `.env.docker`, or random ones printed once in the log. The demo buttons on the login page appear
  only in development.
- Requests that change data are refused when they come from another site. The session cookie is
  `Secure` by default in production.
- Validation errors no longer repeat what was sent (a rejected login used to echo the password).

### Fixed

- A request body with broken Unicode crashed the API (500) instead of being refused (422).
- NUL bytes and out-of-range numbers are refused with 422 on PostgreSQL instead of a server error.
- The seed printed the database URL with its password.
- Next.js 15.5.4 had known critical vulnerabilities, some of them in the middleware that guards the
  app pages: upgraded to 15.5.29, and React to 19.1.10. `js-yaml`, `postcss` and `sharp` are pinned
  to patched versions.
- A model call slower than 30 seconds was cut by the UI's proxy; the limit is now 5 minutes.
- After sign-in, a crafted `next` link could send the browser to another site.

### Changed

- `python -m app.seed --demo` imports 200 bundled example tickets (was 60 read from `data/train.jsonl`).
- `JWT_EXPIRE_DAYS` is replaced by `JWT_EXPIRE_MINUTES` and `SESSION_MAX_DAYS`.
- Python dependencies are pinned in `backend/requirements.lock`; test and lint tools moved to
  `backend/requirements-dev.txt`.
- `backend/Dockerfile` and `frontend/Dockerfile` are replaced by the single `Dockerfile` at the root.

### CI

- Every push runs lint and security rules, dependency audits, the test suite on SQLite and on
  PostgreSQL, the frontend build, and a smoke test of the built image with PostgreSQL.
- Pushing a `v*.*.*` tag publishes the image and a GitHub release with these notes.

### Upgrading from a checkout

- Local databases upgrade in place at startup (two new columns on `users`, one new table).
- A `JWT_SECRET` in `backend/.env` that still holds an old example value is ignored in development
  (a random secret is used instead) and refused in production.
