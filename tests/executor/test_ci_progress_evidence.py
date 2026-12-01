"""The run lifecycle and the release predicates of an in-progress run."""

from __future__ import annotations

import unittest

from merge_guard.executor import ci


class RunLifecycleTests(unittest.TestCase):
    def test_failed_run_with_unfinished_sibling_stays_pending(self):
        # A failed job beside an unfinished sibling.
        for status in ("queued", "in_progress"):
            for conclusion in ("failure", "success"):
                with self.subTest(status=status, conclusion=conclusion):
                    run = {"id": 91, "status": "completed", "conclusion": conclusion}
                    jobs = {"jobs": [
                        {"id": 921, "status": "completed", "conclusion": "failure"},
                        {"id": 922, "status": status, "conclusion": None},
                    ]}
                    normalized = ci.with_job_lifecycle(run, jobs)
                    self.assertEqual(normalized["status"], "in_progress")
                    self.assertIsNone(normalized["conclusion"])
                    self.assertTrue(ci.run_status_supports_progress(normalized))
                    self.assertEqual(run["status"], "completed")

    def test_all_jobs_terminal_preserves_authoritative_conclusion(self):
        run = {"status": "completed", "conclusion": "failure"}
        self.assertIs(ci.with_job_lifecycle(run, {"jobs": [
            {"status": "completed", "conclusion": "failure"},
            {"status": "completed", "conclusion": "success"},
        ]}), run)

    def test_unknown_job_state_cannot_prove_completion(self):
        for row in ({"status": "unexpected"}, {}, None):
            with self.subTest(row=row):
                run = ci.with_job_lifecycle(
                    {"status": "completed", "conclusion": "success"}, {"jobs": [row]}
                )
                self.assertEqual(run["status"], "unknown")
                self.assertIsNone(run["conclusion"])

    def test_blocked_row_beside_a_completed_row_stays_completed(self):
        """a Forgejo-``blocked`` row is not remaining work -- it
        will never turn terminal -- so it must not push the run back to
        ``in_progress`` and hide it from ``evaluate_evidence``."""
        run = {"status": "completed", "conclusion": "failure"}
        jobs = {"jobs": [
            {"status": "completed", "conclusion": "failure"},
            {"status": "queued", "conclusion": None, "forge_status": "blocked"},
        ]}
        self.assertIs(ci.with_job_lifecycle(run, jobs), run)

    def test_queued_without_forge_status_still_becomes_in_progress(self):
        """An ordinary queued row (no ``forge_status: blocked``) is real
        remaining work, so the behaviour from before the blocked-aggregate rule is unchanged."""
        run = {"status": "completed", "conclusion": "failure"}
        jobs = {"jobs": [
            {"status": "completed", "conclusion": "failure"},
            {"status": "queued", "conclusion": None},
        ]}
        normalized = ci.with_job_lifecycle(run, jobs)
        self.assertEqual(normalized["status"], "in_progress")
        self.assertIsNone(normalized["conclusion"])

    def test_blocked_beside_in_progress_still_becomes_in_progress(self):
        """A blocked row does not exempt a genuinely still-running sibling."""
        run = {"status": "completed", "conclusion": "failure"}
        jobs = {"jobs": [
            {"status": "in_progress", "conclusion": None},
            {"status": "queued", "conclusion": None, "forge_status": "blocked"},
        ]}
        normalized = ci.with_job_lifecycle(run, jobs)
        self.assertEqual(normalized["status"], "in_progress")
        self.assertIsNone(normalized["conclusion"])


class ProgressReleasePredicateTests(unittest.TestCase):
    def test_only_an_in_progress_run_supports_progress(self) -> None:
        cases = {
            "queued": False,
            "in_progress": True,
            "completed": False,
            "waiting": False,
        }
        for status, expected in cases.items():
            with self.subTest(status=status):
                self.assertEqual(
                    ci.run_status_supports_progress({"status": status}), expected
                )
        self.assertFalse(ci.run_status_supports_progress({}))

    def _bound_run(self, **overrides: object) -> dict[str, object]:
        run: dict[str, object] = {
            "id": 62,
            "status": "in_progress",
            "event": "pull_request_target",
            "path": ".forgejo/workflows/checks.yml",
            "head_sha": "c" * 40,
            "pull_requests": [
                {"head": {"sha": "c" * 40}, "base": {"sha": "b" * 40}}
            ],
        }
        run.update(overrides)
        return run

    def test_a_bound_run_passes(self) -> None:
        self.assertTrue(
            ci.progress_trust_ok(
                self._bound_run(), ci.FORGEJO_TRUST_PROFILE, "b" * 40, "c" * 40
            )
        )

    def test_every_mismatch_fails_closed(self) -> None:
        cases = {
            "wrong event": {"event": "push"},
            "wrong path": {"path": "somewhere-else.yml"},
            "no pull records": {"pull_requests": []},
            "two pull records": {
                "pull_requests": [
                    {"head": {"sha": "c" * 40}, "base": {"sha": "b" * 40}},
                    {"head": {"sha": "c" * 40}, "base": {"sha": "b" * 40}},
                ]
            },
            "run head inconsistent with its own record": {
                "head_sha": "d" * 40,
                "pull_requests": [
                    {"head": {"sha": "c" * 40}, "base": {"sha": "b" * 40}}
                ],
            },
            "recorded head differs from the lane head": {
                "pull_requests": [
                    {"head": {"sha": "d" * 40}, "base": {"sha": "b" * 40}}
                ]
            },
            "recorded base differs from the lane base": {
                "pull_requests": [
                    {"head": {"sha": "c" * 40}, "base": {"sha": "d" * 40}}
                ]
            },
            "malformed pull record": {"pull_requests": [{"head": "c" * 40}]},
        }
        for name, overrides in cases.items():
            with self.subTest(name=name):
                self.assertFalse(
                    ci.progress_trust_ok(
                        self._bound_run(**overrides),
                        ci.FORGEJO_TRUST_PROFILE,
                        "b" * 40,
                        "c" * 40,
                    ),
                    name,
                )

    def test_a_null_lane_side_of_the_binding_is_not_required(self) -> None:
        """A caller without its own base/head still verifies self-consistency."""
        self.assertTrue(
            ci.progress_trust_ok(
                self._bound_run(), ci.FORGEJO_TRUST_PROFILE, None, None
            )
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
