# warehouse-finder: agent guidelines

This repo uses **pstack** (plugin `pstack@cursor-plugins`, enabled in `.claude/settings.json`).
pstack is written for Cursor. In Claude Code every command takes the `pstack:` prefix.

## Setup state

- Plugin: enabled for this project in `.claude/settings.json`. Start a new session after cloning.
- Model roles: `~/.claude/rules/pstack-models.md` (user-level, budget `large`). Change with `/pstack:setup-pstack`. Never copy role lines into this file.
- Verification skill: **none yet**. Once the app has runnable code, run `/pstack:create-verification-skill` so agents can prove changes on the real app. It writes `.claude/skills/verify-<app>/`.
- Formal verification skill: none. Worth adding (`/pstack:create-formal-verification-skill`) if the lead pipeline gains retries, queues, or a state machine.

## How to start work

Route non-trivial work through `/pstack:poteto-mode`. Give a goal and a check that can pass or fail, in plain words. Do not list skills; the playbook picks them.

```text
/pstack:poteto-mode <what you want>. <how we know it's done>. verify.
```

Examples:

```text
/pstack:poteto-mode add a min-sqft filter to warehouse search. existing results unchanged when unset. verify both.
/pstack:poteto-mode lead dedup misses phone numbers with +91 prefix. repro first, then fix and verify.
```

Small, obvious edits (typo, rename, one-line fix) skip poteto-mode. Rigor costs tokens.

## Pick a skill

| Need | Command |
| --- | --- |
| Any non-trivial task with rigor | `/pstack:poteto-mode` |
| Not sure which skill fits | `/pstack:poteto-help <question>` |
| How code works now / where new code goes | `/pstack:how` |
| Why code is shaped this way | `/pstack:why` |
| Plain explanation of a subsystem | `/pstack:teach` |
| Design before code | `/pstack:architect`, `/pstack:arena`, `/pstack:interrogate` |
| Parallel workers on one problem | `/pstack:swarm` |
| Test-first change | `/pstack:tdd` |
| What a small diff could break | `/pstack:blast-radius` |
| Clean up AI-sounding code or prose | `/pstack:unslop`, `/pstack:no-comments` |
| Check numbers / benchmarks | `/pstack:benchmark-checklist` |
| Agent keeps repeating a mistake | `/pstack:correct` |
| Catch up on this chat | `/pstack:ketchup` |

Principle names steer an agent mid-task, e.g. "fix root causes", "prove it works", "subtract before you add". Full list: `/pstack:poteto-help list principles`.

## Rules for agents in this repo

1. Read the Claude Code adapter once per session before following any pstack skill:
   `~/.claude/plugins/cache/cursor-plugins/pstack/<version>/docs/harness/claude-code.md`.
   It maps Cursor names: `Task` to `Agent`, `AskQuestion` to `AskUserQuestion`, `generalPurpose` to `general-purpose`, `readonly: true` to `Explore`, `environment: "cloud"` to `isolation: "worktree"`.
2. To run another pstack skill from inside a skill, Read its `SKILL.md` and follow it. The `Skill` tool refuses most pstack skills.
3. Map model slugs from the role rule: `opus xhigh` means `model: "opus"`, `effort: "xhigh"`. `inherit-parent` or `auto` means omit `model`.
4. Cursor-only steps (Automations, Bugbot setup, cloud agent dashboards): write `Skipped in Claude Code: <step>. <reason>.` and continue.
5. Do not report a step done until its check ran. Say what was not verified.

## Database conventions

- Stack: SQLAlchemy 2 + Alembic + psycopg 3, Postgres schema `app`. No raw SQL in app code.
- Models live in `database/models.py` (or modules it imports), subclassing `Base`.
- Schema changes go through migrations only: `alembic revision --autogenerate -m "..."`, review the file, then `alembic upgrade head`. `database/00_bootstrap.sql` is only for roles and the database itself.
- Data access goes through repositories: one `Repository[Model]` subclass per model in `database/repositories/`. Callers never build queries themselves.
- Repository methods: `find(primary_key)`, `list(limit, offset)`, `save(record)`, `delete(record)`. They log what they did at INFO (ids only, never contact details).
- Primary keys are named after their table: `search_run_id`, `warehouse_id`, `contact_id`, `audit_log_id`.
- Repositories never commit. The caller owns the transaction: `with session_factory().begin() as session:`.
- Both URLs live in `.env`. Migrations connect with `DATABASE_ADMIN_URL` (crm_owner). The app connects with `DATABASE_URL` (crm_app). Check both with `python database/check_connection.py`.
- Tests: put `TEST_DATABASE_URL` (crm_owner) and `TEST_APP_DATABASE_URL` (crm_app) in `.env`, both pointing at `wh_finder_test` (create it with `database/00_bootstrap_test.sql`), install `python -m pip install -r requirements-dev.txt`, then run `python -m pytest -q -rs`. `tests/conftest.py` loads `.env` and refuses to start if either URL names another database. `test_migrations.py` fails if a model has no matching migration; `test_app_permissions.py` checks what crm_app may and may not do.
- This machine blocks SQLAlchemy's compiled extension. Set `DISABLE_SQLALCHEMY_CEXT_RUNTIME=1`.

## CRM API

- FastAPI app in `crm/app.py` (`create_app`), request/response shapes in `crm/schemas.py`, review rules in `crm/review.py`.
- Run: `python -m crm` (binds 127.0.0.1 on `CRM_PORT`, default 8080). With uvicorn directly, `--port` must equal `CRM_PORT`: any Host header other than `127.0.0.1:<CRM_PORT>` or `localhost:<CRM_PORT>` gets 400. Docs at `/docs`.
- Connects only as crm_app via `DATABASE_URL`; startup fails for any other login.
- Users: `python -m crm.users create <username>` (connects as crm_owner, prompts for the password). crm_app can only read `app.users`.
- Auth: `POST /login` sets an HttpOnly, Secure, SameSite=Strict cookie and returns `csrf_token`. Every other route needs the cookie (401). Every POST also needs header `X-CSRF-Token` (403). `GET /session` returns the token again. No CORS.
- The audit actor is the logged-in username. Request bodies reject an `actor` field (422).
- Reviews load the row with `find_for_update` (SELECT ... FOR UPDATE), so simultaneous reviews apply once.
- Screens: `crm/static` (plain HTML, CSS, JS; served at `/`). Untrusted text goes in via `textContent` only; links only for http(s) URLs. Every response carries the CSP, nosniff and no-referrer headers; no inline scripts or styles (`tests/test_crm_screens.py`).
- Browser test: `tests/test_crm_browser.py` drives the installed Microsoft Edge through Playwright (`channel="msedge"`); never run `playwright install`.
- Failed logins are limited per username (5) and per client (20) in 15 minutes, in memory (429). Single-process only.
- Every change commits once together with its `audit_log` row. Audit details and logs carry ids, statuses and actors only, never phone or email.
- Query code goes in `database/repositories/`, never in `crm/`.
- Sessions run in UTC, so every timestamp the API returns ends in `Z`.

- Packages: `requirements.txt` holds runtime pins, `requirements-dev.txt` adds test tools. Exact versions only (`tests/test_requirements.py`).

## Code style

- Every name we choose (variable, argument, function, class, alias) is at least 4 characters. Use full words: `warehouse`, not `wh`; `record`, not `obj`.
- Indent with 4 spaces, never tabs.
- Log messages say what happened and to which record, e.g. `Saved new Warehouse with key <id>`. Never log passwords, URLs with credentials, phones or emails.
- `tests/test_code_style.py` enforces the name and indent rules on every `.py` file, generated migrations included.

## Safety

- Never commit `.env` or secrets (`.gitignore` covers them).

## Guide

pstack guide (local copy): `~/.claude/plugins/cache/cursor-plugins/pstack/<version>/docs/guide/README.md`.
Public: https://github.com/cursor/plugins/tree/main/pstack/docs/guide
