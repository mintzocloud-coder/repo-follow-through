"""Repo Follow-Through — evidence-backed developer commitments tracker.

Maps promised work to GitHub evidence (issues / PRs / commits / CI runs)
and computes a status for each task with deterministic rules. Nothing here
invents completion: a task is Done only when its linked evidence, as
recorded at last verification, shows a merged PR or a passing CI run.

No network access, no tokens, no email access. Verification is manual in
this MVP: a human opens each evidence link, records the state they saw,
and updates ``last_verified``. A future live-verify step can fill those
fields from the GitHub API, but it must only ever *record* observed state,
never infer completion.

Usage:
    python3 followthrough.py validate [--tasks tasks.json]
    python3 followthrough.py status   [--tasks tasks.json] [--config config.json]
    python3 followthrough.py build    [--tasks tasks.json] [--config config.json]
                                      [--out dashboard.html]

``build`` (the default when no command is given) validates the tasks file
and writes a static dashboard HTML page that renders from file:// with no
server and no external resources.
"""

from __future__ import annotations

import html
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

STATUSES = ("Done", "In progress", "Blocked", "Stale", "Unknown")

EVIDENCE_TYPES = ("issue", "pr", "commit", "ci_run")

# States a human verifier may record for each evidence type. These are
# observed GitHub states only — never inferred.
EVIDENCE_STATES = {
    "issue": ("open", "closed", "blocked"),
    "pr": ("open", "merged", "closed"),
    "commit": ("present",),
    "ci_run": ("success", "failure", "cancelled", "in_progress"),
}

DEFAULT_CONFIG = {"stale_after_days": 14, "dashboard_title": "Repo Follow-Through"}

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
GITHUB_URL_RE = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/.+")


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_config(path="config.json"):
    config = dict(DEFAULT_CONFIG)
    p = Path(path)
    if p.exists():
        config.update(load_json(p))
    return config


def parse_verified(value):
    """Parse a last_verified value (YYYY-MM-DD or ISO datetime) to a date.

    Returns None when the value is missing or unparseable.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _has_blocker(task):
    blocker = task.get("blocker")
    if isinstance(blocker, str) and blocker.strip():
        return True
    for ev in task.get("evidence") or []:
        if ev.get("type") == "issue" and ev.get("state") == "blocked":
            return True
    return False


def _has_done_evidence(task):
    for ev in task.get("evidence") or []:
        if ev.get("type") == "pr" and ev.get("state") == "merged":
            return True
        if ev.get("type") == "ci_run" and ev.get("state") == "success":
            return True
    return False


def _has_progress_evidence(task):
    for ev in task.get("evidence") or []:
        if ev.get("type") == "pr" and ev.get("state") == "open":
            return True
        if ev.get("type") == "commit" and ev.get("state") == "present":
            return True
    return False


def compute_status(task, config=None, today=None):
    """Deterministically compute (status, reason) for one task.

    Precedence (first match wins):
      1. Blocked     — a named blocker is recorded, or a linked issue is
                       recorded as blocked.
      2. Done        — linked evidence shows a merged PR or a passing CI
                       run for this exact task, and no blocker is recorded.
                       A commit alone never proves Done.
      3. Stale       — last_verified is older than ``stale_after_days``
                       and the task is neither Done nor Blocked.
                       Stale means "needs re-verification", not "abandoned".
      4. In progress — a linked open PR or a linked commit exists.
      5. Unknown     — anything else (e.g. only an open issue is linked,
                       or there is no usable evidence at all).

    ``today`` defaults to the current UTC date; pass an explicit date in
    tests so results are reproducible.
    """
    config = config or dict(DEFAULT_CONFIG)
    threshold = int(config.get("stale_after_days", DEFAULT_CONFIG["stale_after_days"]))
    if today is None:
        today = datetime.now(timezone.utc).date()

    if _has_blocker(task):
        return "Blocked", "a blocker is recorded for this task"

    if _has_done_evidence(task):
        for ev in task.get("evidence") or []:
            if ev.get("type") == "pr" and ev.get("state") == "merged":
                return "Done", f"linked PR is merged ({ev.get('url')})"
            if ev.get("type") == "ci_run" and ev.get("state") == "success":
                return "Done", f"linked CI run passed ({ev.get('url')})"

    verified = parse_verified(task.get("last_verified"))
    if verified is not None and (today - verified).days > threshold:
        return "Stale", (
            f"last verified {verified.isoformat()} — "
            f"{(today - verified).days} days ago, over the {threshold}-day threshold"
        )

    if _has_progress_evidence(task):
        for ev in task.get("evidence") or []:
            if ev.get("type") == "pr" and ev.get("state") == "open":
                return "In progress", f"linked PR is open ({ev.get('url')})"
            if ev.get("type") == "commit" and ev.get("state") == "present":
                return "In progress", f"linked commit exists ({ev.get('url')})"

    evidence = task.get("evidence") or []
    if not evidence:
        return "Unknown", "no evidence linked yet"
    return "Unknown", "linked evidence shows no merged PR, passing CI run, open PR or commit"


def validate_tasks(data, config=None):
    """Validate a tasks file. Returns (errors, warnings) — lists of strings.

    Errors are structural problems (bad id, bad date, bad evidence state,
    duplicate ids, ...). Warnings are non-fatal (evidence URL outside the
    task's repo, empty evidence list, stale verification).
    """
    config = config or dict(DEFAULT_CONFIG)
    threshold = int(config.get("stale_after_days", DEFAULT_CONFIG["stale_after_days"]))
    errors, warnings = [], []
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        return ["top level must be an object with a 'tasks' list"], []
    seen_ids = set()
    today = datetime.now(timezone.utc).date()
    for i, task in enumerate(data["tasks"]):
        where = f"tasks[{i}]"
        if not isinstance(task, dict):
            errors.append(f"{where}: task must be an object")
            continue
        tid = task.get("id")
        if not isinstance(tid, str) or not tid.strip():
            errors.append(f"{where}: 'id' must be a non-empty string")
            tid = where
        elif tid in seen_ids:
            errors.append(f"{where}: duplicate task id '{tid}'")
        else:
            seen_ids.add(tid)
        if not isinstance(task.get("title"), str) or not task.get("title", "").strip():
            errors.append(f"{tid}: 'title' must be a non-empty string")
        source = task.get("source")
        if not isinstance(source, dict):
            errors.append(f"{tid}: 'source' must be an object")
        else:
            if not isinstance(source.get("promised_by"), str) or not source.get("promised_by", "").strip():
                errors.append(f"{tid}: 'source.promised_by' must be a non-empty string")
            promised_on = source.get("promised_on")
            if not isinstance(promised_on, str):
                errors.append(f"{tid}: 'source.promised_on' must be a YYYY-MM-DD date string")
            else:
                try:
                    date.fromisoformat(promised_on)
                except ValueError:
                    errors.append(f"{tid}: 'source.promised_on' is not a valid date: {promised_on!r}")
        repo = task.get("repo")
        if not isinstance(repo, str) or not REPO_RE.match(repo or ""):
            errors.append(f"{tid}: 'repo' must look like 'owner/name', got {repo!r}")
            repo = None
        evidence = task.get("evidence")
        if not isinstance(evidence, list):
            errors.append(f"{tid}: 'evidence' must be a list")
            evidence = []
        if isinstance(evidence, list) and not evidence:
            warnings.append(f"{tid}: no evidence linked — status will be Unknown")
        for j, ev in enumerate(evidence):
            ewhere = f"{tid} evidence[{j}]"
            if not isinstance(ev, dict):
                errors.append(f"{ewhere}: evidence must be an object")
                continue
            etype = ev.get("type")
            if etype not in EVIDENCE_TYPES:
                errors.append(f"{ewhere}: 'type' must be one of {list(EVIDENCE_TYPES)}, got {etype!r}")
                continue
            url = ev.get("url")
            if not isinstance(url, str) or not GITHUB_URL_RE.match(url or ""):
                errors.append(f"{ewhere}: 'url' must be a https://github.com/... URL, got {url!r}")
            elif repo and not url.startswith(f"https://github.com/{repo}/"):
                warnings.append(f"{ewhere}: URL is outside the task repo {repo}")
            state = ev.get("state")
            if state not in EVIDENCE_STATES[etype]:
                errors.append(
                    f"{ewhere}: 'state' for {etype} must be one of "
                    f"{list(EVIDENCE_STATES[etype])}, got {state!r}"
                )
        verified = parse_verified(task.get("last_verified"))
        if verified is None:
            errors.append(f"{tid}: 'last_verified' must be a YYYY-MM-DD date or ISO datetime")
        elif (today - verified).days > threshold:
            warnings.append(
                f"{tid}: last verified {verified.isoformat()} "
                f"({(today - verified).days} days ago) — over the {threshold}-day stale threshold"
            )
        blocker = task.get("blocker")
        if blocker is not None and not isinstance(blocker, str):
            errors.append(f"{tid}: 'blocker' must be a string when present")
    return errors, warnings


def render_dashboard(data, config=None):
    """Render the static dashboard HTML for the given tasks data."""
    config = config or dict(DEFAULT_CONFIG)
    threshold = int(config.get("stale_after_days", DEFAULT_CONFIG["stale_after_days"]))
    title = str(config.get("dashboard_title", DEFAULT_CONFIG["dashboard_title"]))
    today = datetime.now(timezone.utc).date()
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    grouped = {s: [] for s in STATUSES}
    for task in data.get("tasks", []):
        status, reason = compute_status(task, config, today)
        grouped[status].append((task, reason))

    def esc(value):
        return html.escape(str(value), quote=True)

    parts = []
    parts.append("<!DOCTYPE html>")
    parts.append("<html lang=\"en\"><head><meta charset=\"utf-8\">")
    parts.append(f"<title>{esc(title)}</title>")
    parts.append("<style>"
                 "body{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#111}"
                 "h1{font-size:1.6rem}h2{margin-top:2rem;border-bottom:2px solid #ddd;padding-bottom:.25rem}"
                 ".count{color:#555;font-weight:normal;font-size:.9rem}"
                 ".task{border:1px solid #ddd;border-radius:8px;padding:1rem;margin:1rem 0}"
                 ".meta{color:#555;font-size:.9rem}.reason{color:#555;font-size:.9rem;font-style:italic}"
                 ".badge{display:inline-block;padding:.1rem .5rem;border-radius:999px;font-size:.8rem;font-weight:600}"
                 ".Done{background:#dcfce7}.In-progress{background:#dbeafe}.Blocked{background:#fee2e2}"
                 ".Stale{background:#fef3c7}.Unknown{background:#e5e7eb}"
                 "a{color:#0366d6}ul{margin:.5rem 0}li{margin:.25rem 0}</style></head><body>")
    parts.append(f"<h1>{esc(title)}</h1>")
    total = sum(len(v) for v in grouped.values())
    summary = " &middot; ".join(f"{s}: {len(grouped[s])}" for s in STATUSES)
    parts.append(f"<p class=\"meta\">{total} tasks &middot; {summary}</p>")
    parts.append(f"<p class=\"meta\">Stale threshold: {threshold} days &middot; Generated {esc(generated)} "
                 f"(statuses are computed from recorded evidence only — nothing is inferred)</p>")
    for status in STATUSES:
        items = grouped[status]
        parts.append(f"<h2>{esc(status)} <span class=\"count\">({len(items)})</span></h2>")
        if not items:
            parts.append("<p class=\"meta\">No tasks in this status.</p>")
        for task, reason in items:
            badge = status.replace(" ", "-")
            parts.append("<div class=\"task\">")
            parts.append(f"<span class=\"badge {badge}\">{esc(status)}</span> "
                         f"<strong>{esc(task.get('title', ''))}</strong> "
                         f"<span class=\"meta\">{esc(task.get('id', ''))}</span>")
            source = task.get("source") or {}
            repo = task.get("repo", "")
            parts.append(f"<p class=\"meta\">Repo: <a href=\"https://github.com/{esc(repo)}\">{esc(repo)}</a>"
                         f" &middot; Promised by {esc(source.get('promised_by', ''))} on "
                         f"{esc(source.get('promised_on', ''))}"
                         f" &middot; Last verified: {esc(task.get('last_verified', ''))}</p>")
            if isinstance(task.get("blocker"), str) and task["blocker"].strip():
                parts.append(f"<p><strong>Blocker:</strong> {esc(task['blocker'])}</p>")
            parts.append("<ul>")
            for ev in task.get("evidence") or []:
                parts.append(f"<li><a href=\"{esc(ev.get('url', ''))}\">{esc(ev.get('url', ''))}</a> "
                             f"<span class=\"meta\">({esc(ev.get('type', ''))} — {esc(ev.get('state', ''))})</span></li>")
            if not task.get("evidence"):
                parts.append("<li class=\"meta\">No evidence linked yet.</li>")
            parts.append("</ul>")
            parts.append(f"<p class=\"reason\">Why {esc(status)}: {esc(reason)}</p>")
            parts.append("</div>")
    parts.append("</body></html>")
    return "\n".join(parts) + "\n"


def _cli(argv):
    args = [a for a in argv if not a.startswith("--")]
    opts = {}
    for a in argv:
        if a.startswith("--") and "=" in a:
            k, v = a[2:].split("=", 1)
            opts[k] = v
    command = args[0] if args else "build"
    tasks_path = opts.get("tasks", "tasks.json")
    config_path = opts.get("config", "config.json")
    out_path = opts.get("out", "dashboard.html")

    try:
        data = load_json(tasks_path)
    except (OSError, json.JSONDecodeError) as e:
        print(f"error: cannot read {tasks_path}: {e}", file=sys.stderr)
        return 2
    config = load_config(config_path)
    errors, warnings = validate_tasks(data, config)
    for w in warnings:
        print(f"warning: {w}")
    if errors:
        for e in errors:
            print(f"error: {e}", file=sys.stderr)
        return 1

    if command == "validate":
        print(f"OK: {len(data['tasks'])} tasks valid ({len(warnings)} warnings)")
        return 0

    if command == "status":
        today = datetime.now(timezone.utc).date()
        counts = {s: 0 for s in STATUSES}
        for task in data["tasks"]:
            status, reason = compute_status(task, config, today)
            counts[status] += 1
            print(f"{task.get('id')}: {status} — {reason}")
        print("counts: " + ", ".join(f"{s}={counts[s]}" for s in STATUSES))
        return 0

    if command == "build":
        Path(out_path).write_text(render_dashboard(data, config), encoding="utf-8")
        today = datetime.now(timezone.utc).date()
        counts = {s: 0 for s in STATUSES}
        for task in data["tasks"]:
            status, _ = compute_status(task, config, today)
            counts[status] += 1
        print(f"wrote {out_path} ({len(data['tasks'])} tasks: "
              + ", ".join(f"{s}={counts[s]}" for s in STATUSES) + ")")
        return 0

    print(f"error: unknown command {command!r} (validate | status | build)", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
