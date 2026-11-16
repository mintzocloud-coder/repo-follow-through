"""Tests for tasks-file validation in followthrough.py. No network access."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from followthrough import validate_tasks

CONFIG = {"stale_after_days": 14}


def valid_data():
    return {
        "tasks": [
            {
                "id": "T-1",
                "title": "Example task",
                "source": {"promised_by": "Alice", "promised_on": "2026-11-01"},
                "repo": "example/repo",
                "evidence": [
                    {
                        "type": "pr",
                        "url": "https://github.com/example/repo/pull/1",
                        "state": "open",
                    }
                ],
                "last_verified": "2026-11-16",
            }
        ]
    }


class TestValidation(unittest.TestCase):
    def test_valid_file_passes(self):
        errors, warnings = validate_tasks(valid_data(), CONFIG)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    def test_sample_tasks_file_passes(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, "tasks.json"), encoding="utf-8") as f:
            data = json.load(f)
        errors, _ = validate_tasks(data, CONFIG)
        self.assertEqual(errors, [])

    def test_top_level_must_have_tasks_list(self):
        errors, _ = validate_tasks({"nope": []}, CONFIG)
        self.assertTrue(errors)

    def test_duplicate_ids_are_errors(self):
        data = valid_data()
        data["tasks"].append(dict(data["tasks"][0]))
        errors, _ = validate_tasks(data, CONFIG)
        self.assertTrue(any("duplicate" in e for e in errors))

    def test_missing_title_is_error(self):
        data = valid_data()
        del data["tasks"][0]["title"]
        errors, _ = validate_tasks(data, CONFIG)
        self.assertTrue(any("title" in e for e in errors))

    def test_bad_promised_on_date_is_error(self):
        data = valid_data()
        data["tasks"][0]["source"]["promised_on"] = "2026-13-40"
        errors, _ = validate_tasks(data, CONFIG)
        self.assertTrue(any("promised_on" in e for e in errors))

    def test_bad_repo_format_is_error(self):
        data = valid_data()
        data["tasks"][0]["repo"] = "not-a-repo"
        errors, _ = validate_tasks(data, CONFIG)
        self.assertTrue(any("repo" in e for e in errors))

    def test_bad_evidence_type_is_error(self):
        data = valid_data()
        data["tasks"][0]["evidence"][0]["type"] = "email"
        errors, _ = validate_tasks(data, CONFIG)
        self.assertTrue(any("type" in e for e in errors))

    def test_non_github_evidence_url_is_error(self):
        data = valid_data()
        data["tasks"][0]["evidence"][0]["url"] = "https://example.com/pull/1"
        errors, _ = validate_tasks(data, CONFIG)
        self.assertTrue(any("url" in e for e in errors))

    def test_bad_evidence_state_is_error(self):
        data = valid_data()
        data["tasks"][0]["evidence"][0]["state"] = "merged"
        # state "merged" is valid for pr, so switch type to issue instead
        data["tasks"][0]["evidence"][0]["type"] = "issue"
        errors, _ = validate_tasks(data, CONFIG)
        self.assertTrue(any("state" in e for e in errors))

    def test_missing_last_verified_is_error(self):
        data = valid_data()
        del data["tasks"][0]["last_verified"]
        errors, _ = validate_tasks(data, CONFIG)
        self.assertTrue(any("last_verified" in e for e in errors))

    def test_unparseable_last_verified_is_error(self):
        data = valid_data()
        data["tasks"][0]["last_verified"] = "yesterday"
        errors, _ = validate_tasks(data, CONFIG)
        self.assertTrue(any("last_verified" in e for e in errors))

    def test_evidence_outside_task_repo_warns(self):
        data = valid_data()
        data["tasks"][0]["evidence"][0]["url"] = "https://github.com/other/repo/pull/1"
        errors, warnings = validate_tasks(data, CONFIG)
        self.assertEqual(errors, [])
        self.assertTrue(any("outside the task repo" in w for w in warnings))

    def test_empty_evidence_warns_but_passes(self):
        data = valid_data()
        data["tasks"][0]["evidence"] = []
        errors, warnings = validate_tasks(data, CONFIG)
        self.assertEqual(errors, [])
        self.assertTrue(any("no evidence linked" in w for w in warnings))


if __name__ == "__main__":
    unittest.main()
