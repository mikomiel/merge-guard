"""The one CI verdict every consumer reads.

Consumers must not each map ci-evidence.v1 onto "is CI green" for
themselves: separate mappings drift, and a consumer that reads ``NOT_RUN`` as
"the run has not started yet" (it means *CI is not required for this lane*)
waits for a run nobody will ever schedule. This file pins the one mapping.

Everything here runs without git, without a forge and without a subprocess:
``derive_verdict`` is pure over an already-derived record.
"""

from __future__ import annotations

import unittest

from merge_guard.executor import ci


def evidence(**overrides: object) -> dict[str, object]:
    """A ci-evidence.v1-shaped record with only the fields the mapping reads."""

    record: dict[str, object] = {
        "schema": "ci-evidence.v1",
        "repository": "acme/core-repo",
        "pull_request": 14,
        "head_sha": "a" * 40,
        "required_profile": "c1",
        "result": "PASS",
        "reason_code": None,
        "retry_after_seconds": None,
        "target_url": "https://forge.example.org/run/7",
        "workflow_run_id": 7,
        "observed_at": "2020-01-01T10:00:00+00:00",
    }
    record.update(overrides)
    # The reason code is checked against the producer's own closed set rather
    # than trusted as a string. A row spelled "CI_NOT_REQUIRED" -- a spelling
    # no code path emits and no set contains -- would pin the NOT_RUN mapping
    # by a name that could never arrive, and the test would keep passing had
    # the real route broken. Checking here rather than in one dedicated test
    # closes the class: every call in this file is covered, including the
    # ones written after this comment.
    reason = record.get("reason_code")
    if reason is not None and reason not in ci.CI_REASON_CODES:
        raise AssertionError(
            f"reason_code {reason!r} is not in CI_REASON_CODES; "
            "this test would pin a shape the producer never emits"
        )
    return record


class DeriveVerdictTests(unittest.TestCase):
    """Every row of the evidence-to-verdict mapping."""

    def test_pass_is_green_and_names_the_required_profile(self) -> None:
        verdict, headline = ci.derive_verdict(evidence())
        self.assertEqual(verdict, "green")
        self.assertEqual(headline, "CI: green (c1)")

    def test_fail_is_red(self) -> None:
        verdict, headline = ci.derive_verdict(evidence(result="FAIL"))
        self.assertEqual(verdict, "red")
        self.assertIn("RED", headline)

    def test_not_run_means_not_required_never_pending(self) -> None:
        """The drift this projection exists to remove.

        ``NOT_RUN`` is CI *not required for this lane*. A consumer that reads
        it as "no run yet" polls for a run that will never be scheduled, so
        this row is pinned by name rather than by shape.
        """

        verdict, headline = ci.derive_verdict(
            evidence(result="NOT_RUN", reason_code="CI_NOT_ONBOARDED")
        )
        self.assertEqual(verdict, "no_run")
        self.assertNotEqual(verdict, "pending")
        self.assertIn("not required", headline)

    def test_unavailable_with_a_retry_hint_is_pending(self) -> None:
        """The hint decides the verdict; it is not advice to repeat in prose.

        ``retry_after_seconds`` rides in the record for any caller that needs
        it, and it is the sole discriminator between ``pending`` and
        ``unavailable``. It is not rendered into the headline: a headline
        ending "re-poll in 60s" would be an instruction to a machine printed
        into human-facing text, and it would instruct exactly the repeated
        polling that a caller should never be told to do.
        """

        record = evidence(
            result="UNAVAILABLE",
            reason_code="CI_RUN_QUEUED",
            retry_after_seconds=60,
        )
        verdict, headline = ci.derive_verdict(record)
        self.assertEqual(verdict, "pending")
        self.assertIn("CI_RUN_QUEUED", headline)
        self.assertNotIn("re-poll", headline)
        self.assertNotIn("60s", headline)
        # The hint itself is untouched — only how it is worded changed.
        self.assertEqual(record["retry_after_seconds"], 60)

    def test_missing_run_with_retry_hint_is_starting(self) -> None:
        """A pushed PR head can precede its Forgejo run-list row."""

        verdict, headline = ci.derive_verdict(
            evidence(
                result="UNAVAILABLE",
                reason_code="CI_RUN_MISSING",
                retry_after_seconds=30,
            )
        )
        self.assertEqual(verdict, "pending")
        self.assertIn("waiting for exact-head run", headline)

    def test_unavailable_without_a_retry_hint_is_terminal(self) -> None:
        """A null hint means asking again will not produce an answer."""

        verdict, headline = ci.derive_verdict(
            evidence(result="UNAVAILABLE", reason_code="CI_API_UNAVAILABLE")
        )
        self.assertEqual(verdict, "unavailable")
        self.assertIn("CI_API_UNAVAILABLE", headline)

    def test_no_pull_request_wins_over_every_other_field(self) -> None:
        """Before the first publish, and after a merge, there is no subject."""

        verdict, headline = ci.derive_verdict(
            evidence(pull_request=None, result="PASS")
        )
        self.assertEqual(verdict, "no_pr")
        self.assertIn("no open pull request", headline)

    def test_missing_run_without_a_pull_request_never_starts_polling(self) -> None:
        verdict, headline = ci.derive_verdict(
            evidence(
                pull_request=None,
                result="UNAVAILABLE",
                reason_code="CI_RUN_MISSING",
                retry_after_seconds=30,
            )
        )
        self.assertEqual(verdict, "no_pr")
        self.assertIn("no open pull request", headline)

    def test_an_unrecognised_result_is_never_read_as_benign(self) -> None:
        verdict, _headline = ci.derive_verdict(evidence(result="SOMETHING_NEW"))
        self.assertEqual(verdict, "unavailable")

    def test_every_verdict_is_in_the_closed_vocabulary(self) -> None:
        results = ["PASS", "FAIL", "NOT_RUN", "UNAVAILABLE", "?"]
        seen = {ci.derive_verdict(evidence(result=r))[0] for r in results}
        seen.add(ci.derive_verdict(evidence(pull_request=None))[0])
        self.assertTrue(seen <= ci.CI_VERDICTS, seen - ci.CI_VERDICTS)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
