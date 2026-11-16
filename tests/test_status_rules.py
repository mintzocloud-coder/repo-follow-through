"""Tests for the deterministic status rules in followthrough.py.

Every test uses synthetic tasks with an explicit ``today`` so results are
reproducible. No network access.
"""

import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from followthrough import compute_status

TODAY = date(2026, 11, 16)
CONFIG = {"stale_after_days": 14}


def task(**overrides):
    base = {
        "id": "T-1",
        "title": "Example task",
        "source": {"promised_by": "Alice", "promised_on": "2026-11-01"},
        "repo": "example/repo",
        "evidence": [],
        "last_verified": "2026-11-16",
    }
    base.update(overrides)
    return base


def ev(etype, state, url="https://github.com/example/repo/pull/1"):
    return {"type": etype, "url": url, "state": state}


class TestDone(unittest.TestCase):
    def test_merged_pr_is_done(self):
        status, _ = compute_status(task(evidence=[ev("pr", "merged")]), CONFIG, TODAY)
        self.assertEqual(status, "Done")

    def test_passing_ci_run_is_done(self):
        status, _ = compute_status(
            task(evidence=[ev("ci_run", "success", "https://github.com/example/repo/actions/runs/1")]),
            CONFIG, TODAY,
        )
        self.assertEqual(status, "Done")

    def test_failed_ci_run_is_not_done(self):
        status, _ = compute_status(
            task(evidence=[ev("ci_run", "failure", "https://github.com/example/repo/actions/runs/1")]),
            CONFIG, TODAY,
        )
        self.assertNotEqual(status, "Done")

    def test_closed_unmerged_pr_is_not_done(self):
        status, _ = compute_status(task(evidence=[ev("pr", "closed")]), CONFIG, TODAY)
        self.assertNotEqual(status, "Done")

    def test_commit_alone_never_proves_done(self):
        status, _ = compute_status(
            task(evidence=[ev("commit", "present", "https://github.com/example/repo/commit/abc")]),
            CONFIG, TODAY,
        )
        self.assertNotEqual(status, "Done")

    def test_done_survives_old_verification(self):
        # Completed work does not go stale.
        status, _ = compute_status(
            task(evidence=[ev("pr", "merged")], last_verified="2026-01-01"), CONFIG, TODAY
        )
        self.assertEqual(status, "Done")


class TestBlocked(unittest.TestCase):
    def test_named_blocker_blocks(self):
        status, _ = compute_status(
            task(evidence=[ev("pr", "merged")], blocker="Waiting on owner approval"),
            CONFIG, TODAY,
        )
        self.assertEqual(status, "Blocked")

    def test_blocked_issue_label_blocks(self):
        status, _ = compute_status(
            task(evidence=[ev("issue", "blocked", "https://github.com/example/repo/issues/1")]),
            CONFIG, TODAY,
        )
        self.assertEqual(status, "Blocked")

    def test_blocked_survives_old_verification(self):
        status, _ = compute_status(
            task(blocker="No API key yet", last_verified="2026-01-01"), CONFIG, TODAY
        )
        self.assertEqual(status, "Blocked")

    def test_blank_blocker_does_not_block(self):
        status, _ = compute_status(
            task(evidence=[ev("pr", "open")], blocker="   "), CONFIG, TODAY
        )
        self.assertEqual(status, "In progress")


class TestStale(unittest.TestCase):
    def test_old_verification_is_stale(self):
        status, _ = compute_status(
            task(evidence=[ev("pr", "open")], last_verified="2026-10-15"), CONFIG, TODAY
        )
        self.assertEqual(status, "Stale")

    def test_exactly_at_threshold_is_not_stale(self):
        # 14 days old on 2026-11-16 is 2026-11-02; rule is strictly over.
        status, _ = compute_status(
            task(evidence=[ev("pr", "open")], last_verified="2026-11-02"), CONFIG, TODAY
        )
        self.assertEqual(status, "In progress")

    def test_one_day_over_threshold_is_stale(self):
        status, _ = compute_status(
            task(evidence=[ev("pr", "open")], last_verified="2026-11-01"), CONFIG, TODAY
        )
        self.assertEqual(status, "Stale")

    def test_custom_threshold_is_respected(self):
        cfg = {"stale_after_days": 30}
        status, _ = compute_status(
            task(evidence=[ev("pr", "open")], last_verified="2026-10-20"), cfg, TODAY
        )
        self.assertEqual(status, "In progress")
        status, _ = compute_status(
            task(evidence=[ev("pr", "open")], last_verified="2026-10-15"), cfg, TODAY
        )
        self.assertEqual(status, "Stale")

    def test_missing_last_verified_is_not_stale(self):
        # Unparseable/missing verification is a validation error, not Stale.
        t = task(evidence=[ev("pr", "open")])
        del t["last_verified"]
        status, _ = compute_status(t, CONFIG, TODAY)
        self.assertEqual(status, "In progress")


class TestInProgressAndUnknown(unittest.TestCase):
    def test_open_pr_is_in_progress(self):
        status, _ = compute_status(task(evidence=[ev("pr", "open")]), CONFIG, TODAY)
        self.assertEqual(status, "In progress")

    def test_commit_is_in_progress(self):
        status, _ = compute_status(
            task(evidence=[ev("commit", "present", "https://github.com/example/repo/commit/abc")]),
            CONFIG, TODAY,
        )
        self.assertEqual(status, "In progress")

    def test_open_issue_alone_is_unknown(self):
        # An open issue proves the work was promised, not that it started.
        status, _ = compute_status(
            task(evidence=[ev("issue", "open", "https://github.com/example/repo/issues/1")]),
            CONFIG, TODAY,
        )
        self.assertEqual(status, "Unknown")

    def test_no_evidence_is_unknown(self):
        status, _ = compute_status(task(evidence=[]), CONFIG, TODAY)
        self.assertEqual(status, "Unknown")

    def test_closed_issue_alone_is_unknown(self):
        status, _ = compute_status(
            task(evidence=[ev("issue", "closed", "https://github.com/example/repo/issues/1")]),
            CONFIG, TODAY,
        )
        self.assertEqual(status, "Unknown")


if __name__ == "__main__":
    unittest.main()
