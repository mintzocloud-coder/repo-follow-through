# Repo Follow-Through

An evidence-backed developer commitments tracker (MVP).

It maps promised work to GitHub evidence — issues, PRs, commits, CI runs —
and computes one status per task: **Done / In progress / Blocked / Stale /
Unknown**. Every status comes with a reason and clickable evidence links,
plus the time the evidence was last verified.

**Core promise: no invented completion.** A task is Done only when its
linked evidence, as recorded at last verification, shows a merged PR or a
passing CI run for that exact task. A commit alone never proves Done. An
open issue alone never proves work started.

## Setup

Requirements: Python 3.10+ (standard library only — no dependencies, no
install step, no paid services).

```bash
python3 followthrough.py validate   # check tasks.json
python3 followthrough.py status     # print computed statuses
python3 followthrough.py build      # validate + write dashboard.html
```

Then open `dashboard.html` in a browser. It is a static file — no server
needed, no external resources, works from `file://`.

## How to import tasks

Edit `tasks.json` by hand. Each task:

```json
{
  "id": "RFT-001",
  "title": "Short description of the promised work",
  "source": {"promised_by": "Who promised it", "promised_on": "2026-11-14"},
  "repo": "owner/repo",
  "evidence": [
    {"type": "pr", "url": "https://github.com/owner/repo/pull/66", "state": "open"}
  ],
  "last_verified": "2026-11-16",
  "blocker": "Optional: a named blocker, e.g. 'Waiting on owner's yes'"
}
```

Field rules:

| Field | Required | Rule |
|---|---|---|
| `id` | yes | Non-empty string, unique across tasks. |
| `title` | yes | Non-empty string. |
| `source.promised_by` | yes | Who promised the work (person or team). |
| `source.promised_on` | yes | `YYYY-MM-DD` date the promise was made. |
| `repo` | yes | `owner/name`. |
| `evidence` | yes (list, may be empty) | Each entry: `type` in `issue` / `pr` / `commit` / `ci_run`, a `https://github.com/...` URL, and a `state` from the allowed list for that type (see below). A URL outside the task's repo is allowed but produces a warning. |
| `last_verified` | yes | `YYYY-MM-DD` date or ISO datetime when a human last opened the evidence links and recorded the states. |
| `blocker` | no | Free-text named blocker. Omit or leave empty when there is none. |

Allowed evidence states (observed GitHub states only — record what you saw,
never infer):

- `issue`: `open`, `closed`, `blocked`
- `pr`: `open`, `merged`, `closed`
- `commit`: `present`
- `ci_run`: `success`, `failure`, `cancelled`, `in_progress`

### Verification workflow

1. Add the task with its evidence links.
2. Open each link, record the state you actually see, set `last_verified`
   to today.
3. Run `python3 followthrough.py build` to refresh the dashboard.
4. Re-verify any task the dashboard flags **Stale**.

## Status rules

Implemented in `compute_status()` in `followthrough.py`. First match wins:

1. **Blocked** — a `blocker` is recorded, or a linked issue is recorded
   with state `blocked`. Blocked beats Done: a merged PR plus an unresolved
   named blocker is still Blocked until the blocker is cleared.
2. **Done** — linked evidence shows a **merged PR** or a **passing CI run**
   for this exact task, and no blocker is recorded. Done never goes stale.
3. **Stale** — `last_verified` is older than the configured threshold and
   the task is neither Done nor Blocked. Stale means "needs re-verification",
   not "abandoned". Re-verifying (updating evidence states +
   `last_verified`) is what clears it.
4. **In progress** — a linked **open PR** or a linked **commit** exists.
5. **Unknown** — anything else: no evidence linked, or only open/closed
   issues linked (an open issue proves the work was promised, not that it
   started).

## Stale threshold

`config.json`:

```json
{"dashboard_title": "Repo Follow-Through", "stale_after_days": 14}
```

Change `stale_after_days` to change the threshold. A task verified exactly
14 days ago is **not** stale; 15 days is. Done and Blocked tasks are never
marked Stale regardless of age.

## GitHub token scopes (for future live verification only)

**This MVP needs no token at all** — verification is manual and the tool
makes no network calls. If a future live-verify step is added (fetching PR
/ run states from the GitHub API), use the minimum read-only scopes:

- **Fine-grained personal access token (preferred):** repository access
  limited to the repos being tracked, with **Contents: Read-only**,
  **Pull requests: Read-only**, **Actions: Read-only** (covers workflow
  runs). No write permissions.
- **Classic PAT (fallback):** `public_repo` if only public repos are
  tracked; `repo` scope only if private repos must be read (note: classic
  `repo` is broader than read-only — prefer fine-grained).

**Never store a token in this repo.** Pass it via environment variable
only (`GITHUB_TOKEN`), never commit it, never put it in `tasks.json` or
`config.json`. The `.gitignore` excludes common secret files as a
backstop, not as a substitute for this rule.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Tests cover the status-rule logic (all five statuses, precedence,
threshold boundary, custom threshold) and import validation (duplicate
ids, bad dates, bad repo format, bad evidence type/state/URL, missing
`last_verified`, warnings). They use synthetic data and make no network
calls.

## What this MVP deliberately does NOT do

- No production launch, no deployment, no server.
- No automatic access to private email (or any email). Evidence is GitHub
  links only.
- No live GitHub fetching — states are recorded by a human at verification
  time, so nothing can be silently "completed" by a stale cache.
- No auto-closing or auto-updating of GitHub issues/PRs.
