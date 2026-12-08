"""The read-only Actions evidence provider and projections.

Provider unit tests run against constructed API response shapes.

Fixture shapes are built from the documented Actions REST contract as
observed on the Forgejo server (the translated workflow-run object with
``pull_requests``, the jobs envelope, text job logs) and from the
GitHub-shaped contract the translator produces. The provider
evaluates the Forgejo trust profile only (``FORGEJO_TRUST_PROFILE``), and
the launcher-at-base-commit file probe is the trust proof.

The four-state vocabulary (PASS/FAIL/NOT_RUN/UNAVAILABLE), the closed
reason codes, and the equal-or-stronger profile table are the substance
this file pins: every row of the evidence-state mapping and of the profile
table is table-tested.
"""

from __future__ import annotations

import unittest

from merge_guard import failure_excerpt
from merge_guard.executor import ci

FORGEJO_LAUNCHER = ci.FORGEJO_LAUNCHER_PATH

# The trust profile and the job profiles of a repository whose one identity job is `checks`.
PRODUCT_TRUST_PROFILE = ci.TrustProfile(event="pull_request", launcher_path=FORGEJO_LAUNCHER)
PRODUCT_JOB_PROFILES = {"checks": "product/checks"}

# Negative fixture: this GitHub launcher path string is only
# the path that must NOT satisfy the Forgejo trust profile.
TRUSTED_LAUNCHER = ".github/workflows/checks.yml"

# The instant ``evaluate`` observes every unit fixture at. The
# observation time is an input rather than a label -- the materialization
# window is measured against it -- so the fixtures that have to be dated
# relative to it share one value instead of spelling the literal twice.
OBSERVED_AT = "2020-01-01T00:00:00Z"


def _dict(value: object) -> dict[str, object]:
    """Narrow a fixture/result value to a dict, asserting the shape."""
    assert isinstance(value, dict)
    return value


def _list(value: object) -> list[object]:
    """Narrow a fixture/result value to a list, asserting the shape."""
    assert isinstance(value, list)
    return value


def _str(value: object) -> str:
    assert isinstance(value, str)
    return value


def _int(value: object) -> int:
    assert isinstance(value, int)
    return value


# --- fixture builders: documented Actions REST shapes -----------------------


def run_record(
    *,
    run_id: int = 7001,
    head_sha: str = "a" * 40,
    base_sha: str = "b" * 40,
    pr_number: int = 1,
    status: str = "completed",
    conclusion: str | None = "success",
    event: str = "pull_request_target",
    path: str = FORGEJO_LAUNCHER,
    workflow_id: int = 3001,
    pull_requests: list[dict[str, object]] | None = None,
    updated_at: str | None = OBSERVED_AT,
) -> dict[str, object]:
    """One workflow-run object in the shape the evaluator consumes.

    The evaluator's one run shape: the Forgejo route's trusted event and
    launcher, with the ``pull_requests`` record that the base/head binding
    check reads. No ``referenced_workflows`` field - it feeds a GitHub-only
    mechanism, and Forgejo emits it on no endpoint at all.

    ``updated_at`` is the run row's last modification, which for a terminal
    run is when it settled; ``gate_backend_forgejo._translated_run`` carries
    it on every Forgejo run record. It defaults to the instant ``evaluate``
    observes, so an unmoved fixture run is freshly settled — the state
    the empty-jobs bound is generous to, and the state that keeps every
    job-dated test above honest, since those close their window while this
    clock says the run settled a moment ago. ``None`` omits the field, which
    is the undated shape that fails open.
    """
    record: dict[str, object] = {
        "id": run_id,
        "name": "checks",
        "head_branch": "task/test",
        "head_sha": head_sha,
        "event": event,
        "status": status,
        "conclusion": conclusion,
        "workflow_id": workflow_id,
        "path": path,
        "run_attempt": 1,
        "run_number": run_id,
        "html_url": f"https://forge.example.invalid/test/repo/actions/runs/{run_id}",
        "pull_requests": (
            pull_requests
            if pull_requests is not None
            else [
                {
                    "id": 9,
                    "number": pr_number,
                    "url": "https://forge.example.invalid/repos/test/repo/pulls/1",
                    "head": {
                        "ref": "task/test",
                        "sha": head_sha,
                        "repo": {
                            "id": 1,
                            "url": "https://forge.example.invalid/repos/test/repo",
                            "name": "repo",
                        },
                    },
                    "base": {
                        "ref": "main",
                        "sha": base_sha,
                        "repo": {
                            "id": 1,
                            "url": "https://forge.example.invalid/repos/test/repo",
                            "name": "repo",
                        },
                    },
                }
            ]
        ),
    }
    if updated_at is not None:
        record["updated_at"] = updated_at
    return record


def evaluate(
    run: dict[str, object] | None,
    *,
    required_profile: str | None = "checks/c1",
    base_sha: str = "b" * 40,
    head_sha: str = "a" * 40,
    pull_request: int | None = 1,
    jobs: dict[str, object] | None = None,
    launcher_file_exists: bool | None = True,
    api_failure: bool = False,
    malformed_response: bool = False,
    trust_profile: ci.TrustProfile | None = None,
    job_profiles: dict[str, str] | None = None,
    require_successful_run: bool = False,
    **extra_facts: object,
) -> dict[str, object]:
    """One evaluate_evidence call with the default trusted lane facts.

    ``trust_profile=None`` OMITS the argument rather than passing Forgejo's
    profile explicitly. That distinction is load-bearing: "a caller that
    forgets the profile still measures the right route" is one of the
    properties tested below, and a helper that always supplied one would make
    the parameter's own default untested by every call in this file.

    ``extra_facts`` are passed on as given, and a fact the test leaves out is
    left out of the call too, so that the evaluator's own default decides it.
    """
    profile_kwargs: dict[str, object] = (
        {} if trust_profile is None else {"trust_profile": trust_profile}
    )
    if job_profiles is not None:
        profile_kwargs["job_profiles"] = job_profiles
    if require_successful_run:
        profile_kwargs["require_successful_run"] = True
    return ci.evaluate_evidence(
        repository="test/repo",
        pull_request=pull_request,
        base_sha=base_sha,
        head_sha=head_sha,
        required_profile=required_profile,
        run=run,
        jobs=jobs if jobs is not None else jobs_payload(),
        launcher_file_exists=launcher_file_exists,
        api_failure=api_failure,
        malformed_response=malformed_response,
        observed_at=OBSERVED_AT,
        **profile_kwargs,
        **extra_facts,
    )


def evaluate_product(
    run: dict[str, object] | None,
    *,
    jobs: dict[str, object] | None = None,
    base_sha: str = "b" * 40,
    api_failure: bool = False,
) -> dict[str, object]:
    return evaluate(
        run,
        required_profile="product/checks",
        base_sha=base_sha,
        jobs=jobs,
        api_failure=api_failure,
        trust_profile=PRODUCT_TRUST_PROFILE,
        job_profiles=PRODUCT_JOB_PROFILES,
        require_successful_run=True,
    )


class ProductProfileEvidenceTests(unittest.TestCase):
    def _run(self, **overrides: object) -> dict[str, object]:
        return run_record(
            event="pull_request",
            path=PRODUCT_TRUST_PROFILE.launcher_path,
            **overrides,
        )

    def test_exact_product_pr_head_and_base_pass(self) -> None:
        evidence = evaluate_product(self._run(), jobs=jobs_payload(name="checks"))
        self.assertEqual((evidence["result"], evidence["accepted_profile"]),
                         ("PASS", "product/checks"))

    def test_stale_product_base_is_not_accepted(self) -> None:
        evidence = evaluate_product(self._run(base_sha="c" * 40),
                                    jobs=jobs_payload(name="checks"))
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_BASE_STALE")

    def test_wrong_event_is_not_accepted_as_product_ci(self) -> None:
        evidence = evaluate_product(
            run_record(path=PRODUCT_TRUST_PROFILE.launcher_path),
            jobs=jobs_payload(name="checks"),
        )
        self.assertEqual(evidence["reason_code"], "CI_WORKFLOW_UNTRUSTED")

    def test_same_head_and_base_from_wrong_pull_request_is_refused(self) -> None:
        evidence = evaluate_product(self._run(pr_number=99),
                                    jobs=jobs_payload(name="checks"))
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"],
                         "CI_PULL_REQUEST_MISMATCH")

    def test_missing_or_skipped_product_job_never_passes(self) -> None:
        missing = evaluate_product(
            self._run(updated_at="2019-12-31T23:49:59Z"), jobs=empty_jobs()
        )
        skipped = evaluate_product(
            self._run(), jobs=jobs_payload(name="checks", conclusion="skipped")
        )
        self.assertEqual(missing["reason_code"], "CI_PROFILE_MISSING")
        self.assertNotEqual(skipped["result"], "PASS")

    def test_red_product_job_fails_and_provider_failure_is_unavailable(self) -> None:
        red = evaluate_product(
            self._run(conclusion="failure"),
            jobs=jobs_payload(name="checks", conclusion="failure"),
        )
        unavailable = evaluate_product(None, api_failure=True)
        self.assertEqual(red["result"], "FAIL")
        self.assertEqual(unavailable["result"], "UNAVAILABLE")

    def test_two_product_identity_jobs_are_ambiguous(self) -> None:
        duplicate = dict(
            _dict(_list(jobs_payload(name="checks")["jobs"])[3]), id=201
        )
        evidence = evaluate_product(
            self._run(), jobs=jobs_payload(name="checks", extra_jobs=[duplicate])
        )
        self.assertEqual(evidence["reason_code"], "CI_RESULT_AMBIGUOUS")

    def test_product_run_itself_must_have_a_successful_closed_conclusion(self) -> None:
        jobs = jobs_payload(name="checks", conclusion="success")
        failed = evaluate_product(self._run(conclusion="failure"), jobs=jobs)
        unknown = evaluate_product(
            self._run(conclusion="action_required"), jobs=jobs
        )
        self.assertEqual((failed["result"], failed["reason_code"]),
                         ("FAIL", "CI_RUN_FAILED"))
        self.assertEqual((unknown["result"], unknown["reason_code"]),
                         ("UNAVAILABLE", "CI_RESPONSE_INVALID"))

    def test_primary_profile_job_still_decides_over_aggregate_failure(self) -> None:
        evidence = evaluate(
            run_record(conclusion="failure"),
            jobs=jobs_payload(identity_conclusion="success"),
        )
        self.assertEqual(evidence["result"], "PASS")

    def test_product_selection_filters_identity_before_run_precedence(self) -> None:
        selection = {
            "event": "pull_request",
            "path": PRODUCT_TRUST_PROFILE.launcher_path,
            "pull_request": 1,
        }
        for product_id, other_id in ((7001, 7002), (7002, 7001)):
            expected = self._run(run_id=product_id)
            other = run_record(
                run_id=other_id,
                event="push",
                path=PRODUCT_TRUST_PROFILE.launcher_path,
                pull_requests=[],
            )
            for candidates in ([expected, other], [other, expected]):
                with self.subTest(
                    product_id=product_id,
                    order=[run["id"] for run in candidates],
                ):
                    selected = ci.select_newest_run(
                        candidates, "a" * 40, **selection
                    )
                    self.assertIs(selected, expected)
                    metadata = ci.selection_metadata(
                        candidates, "a" * 40, selected, **selection
                    )
                    self.assertEqual(
                        metadata["candidate_run_ids"], [product_id]
                    )

    def test_product_identity_filter_survives_job_lifecycle_reselection(self) -> None:
        expected = self._run(run_id=7001, conclusion="failure")
        lifecycle_jobs = jobs_payload(name="checks", conclusion="failure")
        first_job = _dict(_list(lifecycle_jobs["jobs"])[0])
        first_job["status"] = "in_progress"
        normalized = ci.with_job_lifecycle(expected, lifecycle_jobs)
        unrelated = run_record(
            run_id=7002,
            event="workflow_dispatch",
            path=PRODUCT_TRUST_PROFILE.launcher_path,
            pull_requests=[],
        )
        selected = ci.select_newest_run(
            [normalized, unrelated],
            "a" * 40,
            event="pull_request",
            path=PRODUCT_TRUST_PROFILE.launcher_path,
            pull_request=1,
        )
        self.assertIs(selected, normalized)
        self.assertEqual(selected["status"], "in_progress")


def _set_pr_base_sha(run: dict[str, object], sha: str) -> None:
    """Mutate the fixture run's recorded base SHA (binding test helper)."""
    prs = _list(run["pull_requests"])
    pr_record = _dict(prs[0])
    base = _dict(pr_record["base"])
    base["sha"] = sha


def _set_pr_head_sha(run: dict[str, object], sha: str) -> None:
    prs = _list(run["pull_requests"])
    pr_record = _dict(prs[0])
    head = _dict(pr_record["head"])
    head["sha"] = sha


# --- provider unit tests ----------------------------------------------------


class ProfileStrengthTests(unittest.TestCase):
    """The equal-or-stronger table, pinned row by row."""

    def test_the_fixed_strength_order_is_closed(self) -> None:
        self.assertEqual(
            list(ci.POLICY.job_profiles.values()),
            ["checks/c1", "checks/c2", "checks/c3"],
        )

    def test_equal_and_stronger_satisfy(self) -> None:
        for required, observed in (
            ("checks/c1", "checks/c1"),
            ("checks/c2", "checks/c2"),
            ("checks/c2", "checks/c1"),
            ("checks/c3", "checks/c3"),
            ("checks/c3", "checks/c1"),
            ("checks/c3", "checks/c2"),
        ):
            with self.subTest(required=required, observed=observed):
                self.assertTrue(ci.profile_meets_requirement(required, observed))

    def test_weaker_never_satisfies(self) -> None:
        for required, observed in (
            ("checks/c1", "checks/c2"),
            ("checks/c1", "checks/c3"),
            ("checks/c2", "checks/c3"),
        ):
            with self.subTest(required=required, observed=observed):
                self.assertFalse(ci.profile_meets_requirement(required, observed))

    def test_a_stronger_profile_is_bound_to_the_same_evidence(self) -> None:
        """Stronger-satisfies-weaker only after the base/head and
        trusted-workflow checks — which are unconditional in the decision
        tree, so a stronger profile with a stale base never passes."""
        run = run_record(base_sha="stale-base-sha")
        evidence = evaluate(run, required_profile="checks/c3")
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_BASE_STALE")


class NarrowedRunMergeTests(unittest.TestCase):
    """Merge-candidate narrowing: a narrowed run is `c2`.

    `checks.yml` names a non-candidate PR head's narrowed run `c2` and only
    the candidate's full run `c1`. A green narrowed run stays green feedback
    for a C2 lane, and can never satisfy a merge.
    """

    def test_a_green_narrowed_run_is_green_feedback_for_a_c2_lane(self) -> None:
        evidence = evaluate(run_record(), required_profile="checks/c2",
                            jobs=jobs_payload(name="c2"))
        self.assertEqual(evidence["result"], "PASS")
        self.assertEqual(evidence["accepted_profile"], "checks/c2")

    def test_the_candidate_projection_reads_a_narrowed_run_as_insufficient(self) -> None:
        evidence = evaluate(run_record(), required_profile=ci.STRONGEST_PROFILE,
                            jobs=jobs_payload(name="c2"))
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_INSUFFICIENT")

    def test_the_strongest_profile_names_the_deploy_identity_job(self) -> None:
        self.assertEqual(ci.STRONGEST_PROFILE, "checks/c1")
        self.assertEqual(ci.STRONGEST_PROFILE_JOB, "c1")

    def test_only_a_newer_run_still_in_flight_supersedes(self) -> None:
        settled = run_record(run_id=10)
        newer = run_record(run_id=30, status="in_progress", conclusion=None)
        older = run_record(run_id=5, status="in_progress", conclusion=None)
        newer_settled = run_record(run_id=40, status="completed", conclusion="cancelled")
        other_head = run_record(run_id=50, head_sha="z" * 40, status="queued",
                                conclusion=None)
        runs = [older, settled, newer, newer_settled, other_head]
        successor = ci.newer_run_in_flight(runs, settled, "a" * 40)
        self.assertIsNotNone(successor)
        assert successor is not None
        self.assertEqual(successor["id"], 30)
        self.assertIsNone(ci.newer_run_in_flight([older, settled], settled, "a" * 40))
        self.assertIsNone(ci.newer_run_in_flight(runs, {"id": "10"}, "a" * 40))
        self.assertIsNone(ci.newer_run_in_flight(None, settled, "a" * 40))

    def test_a_newer_run_that_ended_without_a_verdict_supersedes_when_none_is_in_flight(
        self,
    ) -> None:
        """a cancelled promoted run must not hide behind the older one.

        Terminal preference ranks only success and failure, so a full run that
        was cancelled, timed out or ended `action_required` would leave the
        narrowed run selected and report a misleading CI_PROFILE_INSUFFICIENT.
        A run still in flight keeps priority; `skipped` (a stray label's
        `-meta-` run) and runs of other heads never supersede.
        """
        settled = run_record(run_id=10)
        older_ended = run_record(run_id=5, status="completed", conclusion="cancelled")
        for conclusion in ("cancelled", "timed_out", "action_required"):
            with self.subTest(conclusion=conclusion):
                ended = run_record(run_id=40, status="completed", conclusion=conclusion)
                earlier = run_record(run_id=30, status="completed", conclusion="cancelled")
                successor = ci.newer_run_in_flight(
                    [older_ended, settled, earlier, ended], settled, "a" * 40)
                self.assertIsNotNone(successor)
                assert successor is not None
                self.assertEqual(successor["id"], 40)
        running = run_record(run_id=30, status="in_progress", conclusion=None)
        cancelled = run_record(run_id=40, status="completed", conclusion="cancelled")
        successor = ci.newer_run_in_flight([settled, running, cancelled], settled, "a" * 40)
        assert successor is not None
        self.assertEqual(successor["id"], 30)
        skipped = run_record(run_id=40, status="completed", conclusion="skipped")
        other_head = run_record(run_id=50, head_sha="z" * 40, status="completed",
                                conclusion="cancelled")
        self.assertIsNone(ci.newer_run_in_flight(
            [older_ended, settled, skipped, other_head], settled, "a" * 40))


class CiEvidenceAnswerTests(unittest.TestCase):
    """``ci.ci_evidence_answer``, the one rule every inspection path asks.

    Pure: the evidence comes from the real evaluator, and the keywords are an
    inspect record's own identity. Main's tip is ``b``, the forge's recorded
    base (the head's fork point) is ``d``, and ``c`` is a main commit between
    them. Every answer is checked against the closed reasons of its state.
    """

    HEAD, TIP, RECORDED, LATER = "a" * 40, "b" * 40, "d" * 40, "c" * 40

    def _answer(self, ci_status: object, **overrides: object) -> tuple[str, str]:
        keywords: dict[str, object] = {
            "pull_request": 1, "head_sha": self.HEAD, "main_tip": self.TIP,
            "recorded_base": self.RECORDED, "narrowed_policy": True, "range_known": True,
            **overrides,
        }
        answer = ci.ci_evidence_answer(ci_status, **keywords)  # type: ignore[arg-type]
        self.assertIn(answer.reason, ci.CI_ANSWER_REASONS[answer.state])
        return (answer.state, answer.reason)

    @staticmethod
    def _status(evidence: dict[str, object], **extra: object) -> dict[str, object]:
        verdict, _headline = ci.derive_verdict(evidence)
        return {"verdict": verdict, "ci_evidence": evidence, **extra}

    def _narrowed(self, run_base: str, *, judged: str | None = None,
                  **extra: object) -> dict[str, object]:
        """A trusted narrowed run on *run_base*, judged against *judged* (default: itself)."""
        return self._status(evaluate(run_record(base_sha=run_base),
                                     required_profile=ci.STRONGEST_PROFILE,
                                     jobs=jobs_payload(name="c2"),
                                     base_sha=judged or run_base), **extra)

    def test_the_states_and_their_reasons_are_closed_and_disjoint(self) -> None:
        reasons = ci.CI_ANSWER_REASONS
        self.assertEqual(set(reasons), {"accepted", "rejected", "unknown"})
        for one, other in (("accepted", "rejected"), ("accepted", "unknown"),
                           ("rejected", "unknown")):
            with self.subTest((one, other)):
                self.assertFalse(reasons[one] & reasons[other])
        # Every evaluator code is a rejection, but the three that say the CI
        # read itself failed: those answer unknown CI_EVIDENCE_UNAVAILABLE.
        undecided = {"CI_API_UNAVAILABLE", "CI_RESPONSE_INVALID", "CI_RESULT_AMBIGUOUS"}
        self.assertLessEqual(ci.CI_REASON_CODES - undecided, reasons["rejected"])
        self.assertFalse(undecided & reasons["rejected"])

    def test_green_is_accepted_without_a_binding(self) -> None:
        """The merge re-reads the exact pair, so green binds nothing here."""
        green = self._status(evaluate(run_record(), required_profile="checks/c2",
                                      jobs=jobs_payload(name="c2")))
        self.assertEqual(green["verdict"], "green")
        for overrides in ({}, {"narrowed_policy": False},
                          {"pull_request": None, "head_sha": None, "main_tip": None,
                           "recorded_base": None, "range_known": False}):
            with self.subTest(overrides):
                self.assertEqual(self._answer(green, **overrides), ("accepted", "GREEN"))
        self.assertEqual(self._answer({"verdict": "green"}), ("accepted", "GREEN"))

    def test_a_narrowed_run_on_a_base_between_the_fork_point_and_mains_tip_is_accepted(
            self) -> None:
        cases: dict[str, dict[str, object]] = {
            "main's tip": self._narrowed(self.TIP),
            "the recorded base": self._narrowed(self.RECORDED),
            "a proven later base": self._narrowed(self.LATER, accepted_run_base=self.LATER),
        }
        for name, status in cases.items():
            with self.subTest(name):
                self.assertEqual(self._answer(status), ("accepted", "NARROWED_RUN"))

    def test_a_narrowed_run_on_any_other_base_is_a_binding_mismatch(self) -> None:
        cases: dict[str, tuple[dict[str, object], dict[str, object]]] = {
            "an unproven later base": (self._narrowed(self.LATER), {}),
            "another proven base": (self._narrowed(self.LATER, accepted_run_base="e" * 40), {}),
            "a proven base that is no SHA": (
                self._narrowed(self.LATER, accepted_run_base="not-a-sha"), {}),
            "main's tip the record does not bind": (self._narrowed(self.TIP),
                                                    {"main_tip": None}),
            "another PR": (self._narrowed(self.TIP), {"pull_request": 2}),
            "no PR": (self._narrowed(self.TIP), {"pull_request": None}),
            "a bool PR": (self._narrowed(self.TIP), {"pull_request": True}),
            "another head": (self._narrowed(self.TIP), {"head_sha": "e" * 40}),
            "no head": (self._narrowed(self.TIP), {"head_sha": None}),
        }
        for name, (status, overrides) in cases.items():
            with self.subTest(name):
                self.assertEqual(self._answer(status, **overrides),
                                 ("rejected", "EVIDENCE_BINDING_MISMATCH"))

    def test_a_narrowed_run_without_a_recorded_base_is_unknown(self) -> None:
        """The fork-point guard holds: no fork point, no narrowed acceptance."""
        for recorded in (None, "invalid", "d" * 39):
            for status in (self._narrowed(self.TIP), self._narrowed(self.RECORDED)):
                with self.subTest(recorded=recorded, base=status["ci_evidence"]):
                    self.assertEqual(self._answer(status, recorded_base=recorded),
                                     ("unknown", "RECORDED_BASE_MISSING"))

    def test_without_the_policy_a_narrowed_run_is_refused_unless_its_range_is_unknown(
            self) -> None:
        status = self._narrowed(self.TIP)
        self.assertEqual(self._answer(status, narrowed_policy=False),
                         ("rejected", "NARROWED_POLICY_OFF"))
        self.assertEqual(self._answer(status, narrowed_policy=False, range_known=False),
                         ("unknown", "RANGE_UNCLASSIFIED"))
        # With the policy the narrowed run needs no class.
        self.assertEqual(self._answer(status, range_known=False), ("accepted", "NARROWED_RUN"))

    def test_a_stale_base_run_answers_with_its_run_base_proof(self) -> None:
        evidence = _dict(self._narrowed(self.LATER, judged=self.RECORDED)["ci_evidence"])
        self.assertEqual(evidence["reason_code"], "CI_BASE_STALE")
        cases: dict[str, tuple[dict[str, object], tuple[str, str]]] = {
            "no proof asked": ({}, ("rejected", "CI_BASE_STALE")),
            "refused": ({"run_base_proof": "refused"}, ("rejected", "RUN_BASE_OUTSIDE_RANGE")),
            "could not run": ({"run_base_proof": "unknown"}, ("unknown", "MAIN_TIP_MISSING")),
        }
        for policy in (True, False):
            for name, (proof, expected) in cases.items():
                with self.subTest(name, policy=policy):
                    status = self._status(evidence, **proof)
                    self.assertEqual(self._answer(status, narrowed_policy=policy), expected)
                    self.assertEqual(self._answer(status, narrowed_policy=policy,
                                                  recorded_base=None),
                                     ("unknown", "RECORDED_BASE_MISSING"))

    def test_an_insufficient_success_of_an_unknown_range_is_unknown(self) -> None:
        """A range classified C1 only because it is unknown is no refusal."""
        success = self._status(evaluate(run_record(), required_profile="checks/c2",
                                        jobs=jobs_payload(name="c3")))
        failure = self._status(evaluate(run_record(conclusion="failure"),
                                        required_profile="checks/c2",
                                        jobs=jobs_payload(name="c3", conclusion="failure")))
        for status in (success, failure):
            self.assertEqual(_dict(status["ci_evidence"])["reason_code"],
                             "CI_PROFILE_INSUFFICIENT")
        self.assertEqual(self._answer(success), ("rejected", "CI_PROFILE_INSUFFICIENT"))
        self.assertEqual(self._answer(success, range_known=False),
                         ("unknown", "RANGE_UNCLASSIFIED"))
        self.assertEqual(self._answer(failure, range_known=False),
                         ("rejected", "CI_PROFILE_INSUFFICIENT"))

    def test_a_ci_read_that_could_not_complete_is_unknown(self) -> None:
        record = run_record()
        prs = _list(record["pull_requests"])
        cases: dict[str, object] = {
            "listing failed": self._status(evaluate(run_record(), api_failure=True)),
            "payload invalid": self._status(evaluate(run_record(), malformed_response=True)),
            "two PR records": self._status(evaluate(
                run_record(pull_requests=[_dict(prs[0]), _dict(prs[0])]))),
            "no CI read": None,
            "not a mapping": [("verdict", "red")],
            "no evidence": {"verdict": "red"},
            "evidence not a mapping": {"verdict": "unavailable", "ci_evidence": "x"},
        }
        undecided = {"CI_API_UNAVAILABLE", "CI_RESPONSE_INVALID", "CI_RESULT_AMBIGUOUS"}
        for name, status in cases.items():
            with self.subTest(name):
                if isinstance(status, dict) and isinstance(status.get("ci_evidence"), dict):
                    self.assertIn(status["ci_evidence"]["reason_code"], undecided)
                self.assertEqual(self._answer(status), ("unknown", "CI_EVIDENCE_UNAVAILABLE"))

    def test_any_other_evidence_is_rejected_with_its_own_reason(self) -> None:
        cases: dict[str, tuple[dict[str, object], str]] = {
            "red": (self._status(evaluate(run_record(conclusion="failure"),
                                          required_profile="checks/c2",
                                          jobs=jobs_payload(name="c2", conclusion="failure"))),
                    "CI_RUN_FAILED"),
            "pending": (self._status(evaluate(run_record(status="in_progress", conclusion=None),
                                              required_profile=ci.STRONGEST_PROFILE)),
                        "CI_RUN_IN_PROGRESS"),
            "stale head": (self._status(evaluate(run_record(head_sha="e" * 40),
                                                 required_profile=ci.STRONGEST_PROFILE,
                                                 jobs=jobs_payload(name="c2"))),
                           "CI_HEAD_STALE"),
            "an unlisted code": ({"verdict": "red",
                                  "ci_evidence": {"reason_code": "SOMETHING_NEW"}},
                                 "PR_CI_NOT_GREEN"),
            "a code that is no string": ({"verdict": "red",
                                          "ci_evidence": {"reason_code": {"x": 1}}},
                                         "PR_CI_NOT_GREEN"),
        }
        for name, (status, reason) in cases.items():
            with self.subTest(name):
                self.assertEqual(self._answer(status), ("rejected", reason))


class EvidenceStateMappingTests(unittest.TestCase):
    """The four-state mapping, row by row. Only the four states may ever
    appear in ``result``; pending is not a fifth state."""

    ALLOWED_RESULTS = {"PASS", "FAIL", "NOT_RUN", "UNAVAILABLE"}  # noqa: RUF012

    def test_pending_is_not_a_fifth_state(self) -> None:
        queued = evaluate(run_record(status="queued", conclusion=None))
        in_flight = evaluate(run_record(status="in_progress", conclusion=None))
        for evidence in (queued, in_flight):
            self.assertIn(evidence["result"], self.ALLOWED_RESULTS)
            self.assertEqual(evidence["result"], "UNAVAILABLE")

    def test_queued_and_in_progress_carry_bounded_retry_hints(self) -> None:
        queued = evaluate(run_record(status="queued", conclusion=None))
        in_flight = evaluate(run_record(status="in_progress", conclusion=None))
        self.assertEqual(queued["reason_code"], "CI_RUN_QUEUED")
        self.assertEqual(queued["retry_after_seconds"], 60)
        self.assertEqual(in_flight["reason_code"], "CI_RUN_IN_PROGRESS")
        self.assertEqual(in_flight["retry_after_seconds"], 30)

    def test_green_required_profile_is_pass(self) -> None:
        evidence = evaluate(run_record())
        self.assertEqual(evidence["result"], "PASS")
        self.assertIsNone(evidence["reason_code"])
        self.assertEqual(evidence["accepted_profile"], "checks/c1")
        self.assertEqual(evidence["observed_profiles"], ["checks/c1"])
        self.assertEqual(evidence["required_profile"], "checks/c1")
        self.assertIs(evidence["failure_summary_available"], False)
        self.assertIsNone(evidence["trusted_workflow_ref"])
        self.assertEqual(evidence["workflow_run_id"], 7001)

    def test_pass_reports_real_per_job_timing(self) -> None:
        """job_timings is the SSH-less route to real CI duration -- straight
        from the same jobs-endpoint response the identity check already
        fetches, no second API call."""
        jobs = jobs_payload()
        for job in jobs["jobs"]:
            if job["name"] == "c1":
                job["started_at"] = "2020-01-01T00:00:00Z"
                job["completed_at"] = "2020-01-01T00:03:22Z"
        evidence = evaluate(run_record(), jobs=jobs)
        self.assertEqual(evidence["result"], "PASS")
        self.assertEqual(
            [timing["id"] for timing in evidence["job_timings"]], evidence["job_ids"]
        )
        timings_by_name = {timing["name"]: timing for timing in evidence["job_timings"]}
        c1_timing = timings_by_name["c1"]
        self.assertEqual(c1_timing["id"], 200)
        self.assertEqual(c1_timing["started_at"], "2020-01-01T00:00:00Z")
        self.assertEqual(c1_timing["completed_at"], "2020-01-01T00:03:22Z")
        self.assertEqual(c1_timing["duration_seconds"], 202)

    def test_missing_timestamp_yields_none_duration_not_a_guess(self) -> None:
        jobs = jobs_payload()
        for job in jobs["jobs"]:
            if job["name"] == "c1":
                job["completed_at"] = None
        evidence = evaluate(run_record(), jobs=jobs)
        c1_timing = next(t for t in evidence["job_timings"] if t["name"] == "c1")
        self.assertIsNone(c1_timing["completed_at"])
        self.assertIsNone(c1_timing["duration_seconds"])

    def test_unparsable_timestamp_yields_none_duration_not_a_raise(self) -> None:
        jobs = jobs_payload()
        for job in jobs["jobs"]:
            if job["name"] == "c1":
                job["started_at"] = "not-a-timestamp"
        evidence = evaluate(run_record(), jobs=jobs)
        c1_timing = next(t for t in evidence["job_timings"] if t["name"] == "c1")
        self.assertEqual(c1_timing["started_at"], "not-a-timestamp")
        self.assertIsNone(c1_timing["duration_seconds"])

    def test_unavailable_carries_no_job_timings(self) -> None:
        """A run the gate never accepted has no jobs to time -- job_timings
        is empty for every UNAVAILABLE/NOT_RUN path, the same way job_ids
        already is."""
        evidence = evaluate(None, required_profile="checks/c1")
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_RUN_MISSING")
        self.assertEqual(evidence["job_timings"], [])

    def test_stronger_c1_satisfies_c3_requirement(self) -> None:
        evidence = evaluate(run_record(), required_profile="checks/c3")
        self.assertEqual(evidence["result"], "PASS")
        self.assertEqual(evidence["accepted_profile"], "checks/c1")

    def test_failed_required_profile_is_fail(self) -> None:
        run = run_record(conclusion="failure")
        evidence = evaluate(run, jobs=jobs_payload(identity_conclusion="failure"))
        self.assertEqual(evidence["result"], "FAIL")
        self.assertEqual(evidence["reason_code"], "CI_RUN_FAILED")
        self.assertIsNone(evidence["accepted_profile"])
        self.assertIs(evidence["failure_summary_available"], True)

    def test_weaker_profile_is_unavailable_not_fail(self) -> None:
        """A weaker profile ran instead of the required one: the run did not
        fail the required profile, it never ran it."""
        run = run_record(conclusion="success")
        evidence = evaluate(
            run,
            required_profile="checks/c1",
            jobs=jobs_payload(identity_job="c2", identity_conclusion="success"),
        )
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_INSUFFICIENT")
        self.assertEqual(evidence["observed_profiles"], ["checks/c2"])

    def test_no_identity_job_ran_is_profile_missing(self) -> None:
        run = run_record(conclusion="success")
        evidence = evaluate(
            run,
            jobs={
                "total_count": 2,
                "jobs": [
                    {
                        "id": 1,
                        "run_id": 7001,
                        "name": "suites",
                        "workflow_name": "reusable",
                        "status": "completed",
                        "conclusion": "success",
                        "steps": [],
                    },
                    {
                        # `run_id` on both, so the reason this run reports no
                        # profile is the SKIPPED c1 below and nothing else. The
                        # identity proof also requires run membership, and
                        # without these the jobs would be excluded one stage
                        # earlier -- the same verdict for a different reason,
                        # which is how a test stops testing what it says.
                        "id": 2,
                        "run_id": 7001,
                        "name": "c1",
                        "workflow_name": "reusable",
                        "status": "completed",
                        "conclusion": "skipped",
                        "steps": [],
                    },
                ],
            },
        )
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_MISSING")
        self.assertIsNone(evidence["retry_after_seconds"])

    def test_identity_job_not_yet_materialized_is_pending(self) -> None:
        """Forgejo may settle the run before listing its dependent c1 job."""
        jobs = jobs_payload()
        jobs["jobs"] = [
            job for job in _list(jobs["jobs"]) if _dict(job)["name"] != "c1"
        ]

        evidence = evaluate(run_record(conclusion="failure"), jobs=jobs)

        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_PENDING")
        self.assertEqual(
            evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )
        verdict, _headline = ci.derive_verdict(evidence)
        self.assertEqual(verdict, "pending")

    def test_identity_job_still_running_is_pending(self) -> None:
        jobs = jobs_payload()
        c1 = next(
            _dict(job) for job in _list(jobs["jobs"]) if _dict(job)["name"] == "c1"
        )
        c1["status"] = "in_progress"
        c1["conclusion"] = None

        evidence = evaluate(run_record(conclusion="failure"), jobs=jobs)

        self.assertEqual(evidence["reason_code"], "CI_PROFILE_PENDING")
        self.assertEqual(
            evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )

    # --- the materialization window has an end ---------------------
    #
    # ``evaluate`` observes at 2020-01-01T00:00:00Z, so a job's own
    # ``completed_at`` is what places these runs before or after the bound.

    def test_a_run_with_no_profile_job_goes_missing_once_the_window_closes(
        self,
    ) -> None:
        """A run with conclusion failure.

        A workflow revision that named its only job ``validate`` has no
        c1/c2/c3 row and never will, so an unbounded provider would answer
        CI_PROFILE_PENDING with a 30-second retry hint on every read,
        forever. Ten minutes after the last job completed there
        is nothing left to wait for.
        """
        evidence = evaluate(
            run_record(conclusion="failure"),
            jobs=validate_only_jobs(completed_at="2019-12-31T23:50:00Z"),
        )

        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_MISSING")
        self.assertIsNone(evidence["retry_after_seconds"])
        verdict, headline = ci.derive_verdict(evidence)
        self.assertEqual(verdict, "unavailable")
        # The candidate run's own conclusion, so the line cannot be read as
        # "CI never ran": it ran, and proved nothing the gate accepts.
        self.assertIn("concluded failure", headline)
        self.assertIn("Republish a new head", headline)
        self.assertIn("c1/c2/c3 identity job", headline)
        self.assertIn("CI_PROFILE_MISSING", headline)

    def test_the_same_run_is_still_pending_inside_the_window(self) -> None:
        """Thirty seconds after the same run settled, nothing has changed
        about today's answer. The bound is the whole of the new behaviour."""
        evidence = evaluate(
            run_record(conclusion="failure"),
            jobs=validate_only_jobs(completed_at="2019-12-31T23:59:30Z"),
        )

        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_PENDING")
        self.assertEqual(
            evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )
        self.assertEqual(ci.derive_verdict(evidence)[0], "pending")

    def test_a_job_still_running_holds_the_window_open_past_the_bound(
        self,
    ) -> None:
        """The bound closes on elapsed time AND on the run having no work
        left. A run with a job in flight may still produce an identity job,
        whatever its other completions say, so the clock alone must not be
        able to make this terminal."""
        jobs = validate_only_jobs(completed_at="2019-12-31T23:50:00Z")
        rows = _list(jobs["jobs"])
        rows.append(
            dict(
                _dict(rows[0]),
                id=901,
                name="late",
                status="in_progress",
                conclusion=None,
                completed_at=None,
            )
        )
        jobs["total_count"] = len(rows)

        evidence = evaluate(run_record(conclusion="failure"), jobs=jobs)

        self.assertEqual(evidence["reason_code"], "CI_PROFILE_PENDING")
        self.assertEqual(
            evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )

    # --- a Forgejo-blocked aggregate job never starts --------------
    #
    # Forgejo can kill a leaf job (conclusion ``failure``) while its
    # aggregate identity job sits in Forgejo's own ``blocked`` status
    # forever -- it will never be scheduled, because the dependency it
    # waited on already concluded. ``blocked`` translates to GitHub's
    # ``queued`` (``forge_status`` carries the untranslated word), so
    # ``_materialization_window_closed`` alone can never close here: it
    # requires every job row, including the blocked one, to read
    # ``completed``. ``evaluate`` observes at ``OBSERVED_AT``, so a job's
    # own value only ever set here is the identity job's ``forge_status``.

    @staticmethod
    def _blocked_c1_jobs(
        *, extra_jobs: list[dict[str, object]] | None = None
    ) -> dict[str, object]:
        """``jobs_payload()`` with ``c1`` Forgejo-``blocked`` and one
        sibling leaf (``leaf-test``) killed with conclusion
        ``failure`` -- the blocked-aggregate shape (one leaf
        killed, c1 blocked)."""
        jobs = jobs_payload(extra_jobs=extra_jobs)
        for job in _list(jobs["jobs"]):
            job = _dict(job)
            if job["name"] == "c1":
                job["status"] = "queued"
                job["conclusion"] = None
                job["forge_status"] = "blocked"
                job.pop("started_at", None)
                job.pop("completed_at", None)
            elif job["name"] == "leaf-test":
                job["conclusion"] = "failure"
        return jobs

    def test_blocked_aggregate_past_the_window_is_fail(self) -> None:
        """(a) c1 blocked, every sibling completed (one a failure), the
        run's own ``updated_at`` ten minutes stale: the aggregate never
        started after its dependencies concluded and never will."""
        jobs = self._blocked_c1_jobs()
        run = run_record(conclusion="failure", updated_at="2019-12-31T23:50:00Z")

        evidence = evaluate(run, jobs=jobs)

        self.assertEqual(evidence["result"], "FAIL")
        self.assertEqual(evidence["reason_code"], "CI_RUN_FAILED")
        self.assertIsNone(evidence["accepted_profile"])
        self.assertIsNone(evidence["retry_after_seconds"])
        self.assertIs(evidence["failure_summary_available"], True)

    def test_blocked_aggregate_inside_the_window_is_pending(self) -> None:
        """(b) The same shape, thirty seconds after the run settled: nothing
        proves the aggregate is abandoned yet."""
        jobs = self._blocked_c1_jobs()
        run = run_record(conclusion="failure", updated_at="2019-12-31T23:59:30Z")

        evidence = evaluate(run, jobs=jobs)

        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_PENDING")
        self.assertEqual(
            evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )

    def test_blocked_aggregate_with_a_sibling_still_running_is_pending(
        self,
    ) -> None:
        """(c) A sibling still ``in_progress`` past the window: the blocked
        job may yet be unblocked by work that has not finished, so the
        clock alone must not be able to make this terminal."""
        jobs = self._blocked_c1_jobs()
        for job in _list(jobs["jobs"]):
            job = _dict(job)
            if job["name"] == "leaf-test":
                job["status"] = "in_progress"
                job["conclusion"] = None
                job["completed_at"] = None
        run = run_record(conclusion="failure", updated_at="2019-12-31T23:50:00Z")

        evidence = evaluate(run, jobs=jobs)

        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_PENDING")
        self.assertEqual(
            evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )

    def test_blocked_aggregate_with_no_run_updated_at_is_pending(self) -> None:
        """(d) Every sibling completed, but the run carries no ``updated_at``
        to age: no age known must never read as a closed window."""
        jobs = self._blocked_c1_jobs()
        run = run_record(conclusion="failure", updated_at=None)

        evidence = evaluate(run, jobs=jobs)

        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_PENDING")
        self.assertEqual(
            evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )

    def test_merely_queued_aggregate_past_the_window_stays_pending(
        self,
    ) -> None:
        """(e) c1 genuinely ``queued`` (not Forgejo-``blocked``) past the
        window: only the word ``blocked`` is terminal -- an ordinary queued
        job may yet run, however stale the run's ``updated_at`` is."""
        jobs = jobs_payload()
        for job in _list(jobs["jobs"]):
            job = _dict(job)
            if job["name"] == "c1":
                job["status"] = "queued"
                job["conclusion"] = None
                job.pop("started_at", None)
                job.pop("completed_at", None)
            elif job["name"] == "leaf-test":
                job["conclusion"] = "failure"
        run = run_record(conclusion="failure", updated_at="2019-12-31T23:50:00Z")

        evidence = evaluate(run, jobs=jobs)

        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_PENDING")
        self.assertEqual(
            evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )

    def test_production_sequence_blocked_aggregate_pending_then_fails(
        self,
    ) -> None:
        """(a) the forge module's own sequence: ``with_job_lifecycle`` normalizes
        the run before ``evaluate_evidence`` sees it. Without the blocked-aggregate
        rule in ``with_job_lifecycle`` a blocked c1 would flip the run to
        ``in_progress``, and CI_RUN_IN_PROGRESS would hide this branch
        entirely."""
        jobs = self._blocked_c1_jobs()

        stale_run = run_record(
            conclusion="failure", updated_at="2019-12-31T23:50:00Z"
        )
        normalized_stale = ci.with_job_lifecycle(stale_run, jobs)
        self.assertEqual(normalized_stale["status"], "completed")
        failed = evaluate(normalized_stale, jobs=jobs)
        self.assertEqual(failed["result"], "FAIL")
        self.assertEqual(failed["reason_code"], "CI_RUN_FAILED")

        fresh_run = run_record(
            conclusion="failure", updated_at="2019-12-31T23:59:30Z"
        )
        normalized_fresh = ci.with_job_lifecycle(fresh_run, jobs)
        self.assertEqual(normalized_fresh["status"], "completed")
        pending = evaluate(normalized_fresh, jobs=jobs)
        self.assertEqual(pending["result"], "UNAVAILABLE")
        self.assertEqual(pending["reason_code"], "CI_PROFILE_PENDING")

    def test_blocked_non_profile_row_without_a_profile_row_is_not_fail(
        self,
    ) -> None:
        """(c) A blocked row outside c1/c2/c3, with no profile row present
        at all: an unrelated blocked job must not read as a stranded
        identity job."""
        jobs = jobs_payload()
        jobs["jobs"] = [
            job
            for job in _list(jobs["jobs"])
            if _dict(job)["name"] not in ("c1", "c2", "c3")
        ]
        for job in _list(jobs["jobs"]):
            job = _dict(job)
            if job["name"] == "suites":
                job["status"] = "queued"
                job["conclusion"] = None
                job["forge_status"] = "blocked"
                job.pop("started_at", None)
                job.pop("completed_at", None)
        run = run_record(conclusion="failure", updated_at="2019-12-31T23:50:00Z")

        evidence = evaluate(run, jobs=jobs)

        self.assertNotEqual(evidence["result"], "FAIL")

    # --- a Forgejo-blocked RUN behind a failed job -----------------
    #
    # A lost CI worker leaves the run itself ``blocked`` with
    # no conclusion: one job ``failure``, its dependents ``blocked`` for ever.
    # ``blocked`` translates to ``queued``, so the run would read ``CI_RUN_QUEUED``
    # with no job read, never red, and a CI rerun would refuse it. The raw word
    # on the RUN (``forge_status``) is the signal the blocked-aggregate rule only had on jobs.
    # The blocked-aggregate shape (a ``completed`` run with a blocked aggregate)
    # carries no ``blocked`` run status and keeps its age window.

    @staticmethod
    def _blocked_run(forge_status: str = "blocked") -> dict[str, object]:
        """The run as ``_translated_run`` hands it over: the raw word kept
        beside the translated ``queued`` pair. ``run_record``'s default
        ``updated_at`` is the instant ``evaluate`` observes, so the run has
        just settled: a red read cannot lean on the blocked-aggregate age."""
        return {
            **run_record(status="queued", conclusion=None),
            "forge_status": forge_status,
        }

    @staticmethod
    def _stranded_jobs() -> dict[str, object]:
        """One job ``failure`` (``leaf-test``), its dependents ``c1``
        and ``status`` Forgejo-``blocked``, ``suites`` ``success``, and the
        two other profile jobs ``skipped``."""
        jobs = jobs_payload()
        for job in _list(jobs["jobs"]):
            job = _dict(job)
            if job["name"] == "leaf-test":
                job["conclusion"] = "failure"
                job["forge_status"] = "failure"
            elif job["name"] in ("c1", "status"):
                job["status"] = "queued"
                job["conclusion"] = None
                job["forge_status"] = "blocked"
                job.pop("started_at", None)
                job.pop("completed_at", None)
        return jobs

    @staticmethod
    def _set_job(
        jobs: dict[str, object], name: str, **change: object
    ) -> dict[str, object]:
        for job in _list(jobs["jobs"]):
            if _dict(job)["name"] == name:
                _dict(job).update(change)
        return jobs

    def test_a_blocked_run_behind_a_failed_job_is_red(self) -> None:
        """(a) The run reads as the failed run it is, the failed job named."""
        jobs = self._stranded_jobs()

        run = ci.with_job_lifecycle(self._blocked_run(), jobs)
        evidence = evaluate(run, jobs=jobs)

        self.assertEqual((run["status"], run["conclusion"]), ("completed", "failure"))
        self.assertEqual(run["forge_status"], "blocked")
        self.assertEqual(evidence["result"], "FAIL")
        self.assertEqual(evidence["reason_code"], "CI_RUN_FAILED")
        self.assertIsNone(evidence["accepted_profile"])
        self.assertIsNone(evidence["retry_after_seconds"])
        self.assertIs(evidence["failure_summary_available"], True)
        self.assertEqual(ci.derive_verdict(evidence)[0], "red")
        self.assertEqual(
            [_str(_dict(job)["name"]) for job in ci.failed_jobs_of(jobs)],
            ["leaf-test"],
        )

    def test_a_blocked_run_with_a_timed_out_job_is_red(self) -> None:
        jobs = self._set_job(
            self._stranded_jobs(), "leaf-test", conclusion="timed_out"
        )

        run = ci.with_job_lifecycle(self._blocked_run(), jobs)

        self.assertEqual(evaluate(run, jobs=jobs)["result"], "FAIL")

    def test_a_blocked_run_that_is_not_stranded_by_a_failed_job_stays_queued(
        self,
    ) -> None:
        """(c) Negative controls: each variation must still read pending
        ``CI_RUN_QUEUED``, because work may yet run or nothing failed."""
        cases: dict[str, tuple[dict[str, object], dict[str, object]]] = {
            "no failed job": (
                self._blocked_run(),
                self._set_job(
                    self._stranded_jobs(),
                    "leaf-test",
                    conclusion="success",
                    forge_status="success",
                ),
            ),
            "a cancelled job is not a failure": (
                self._blocked_run(),
                self._set_job(
                    self._stranded_jobs(),
                    "leaf-test",
                    conclusion="cancelled",
                    forge_status="cancelled",
                ),
            ),
            "a waiting row beside the failed job": (
                self._blocked_run(),
                self._set_job(
                    self._stranded_jobs(),
                    "status",
                    status="queued",
                    forge_status="waiting",
                ),
            ),
            "a running row beside the failed job": (
                self._blocked_run(),
                self._set_job(
                    self._stranded_jobs(),
                    "status",
                    status="in_progress",
                    forge_status="running",
                ),
            ),
            "a waiting run, not a blocked one": (
                self._blocked_run("waiting"),
                self._stranded_jobs(),
            ),
            "a run with no raw word": (
                run_record(status="queued", conclusion=None),
                self._stranded_jobs(),
            ),
            "an empty job list": (self._blocked_run(), {"jobs": []}),
            "an unreadable job list": (self._blocked_run(), {"jobs": [None]}),
            "no job list": (self._blocked_run(), {"jobs": None}),
        }
        for label, (run, jobs) in cases.items():
            with self.subTest(label):
                normalized = ci.with_job_lifecycle(run, jobs)
                self.assertEqual(normalized, run)
                evidence = evaluate(normalized, jobs=jobs)
                self.assertEqual(evidence["result"], "UNAVAILABLE")
                self.assertEqual(evidence["reason_code"], "CI_RUN_QUEUED")
                self.assertEqual(ci.derive_verdict(evidence)[0], "pending")

    def test_only_a_blocked_run_reads_its_jobs_before_it_is_terminal(self) -> None:
        """A merely queued or waiting run is still decided without a read."""
        self.assertTrue(ci.needs_jobs_fetch(self._blocked_run()))
        for status, forge_status in (
            ("queued", "queued"),
            ("queued", "waiting"),
            ("in_progress", "running"),
        ):
            with self.subTest(forge_status):
                run = {
                    **run_record(status=status, conclusion=None),
                    "forge_status": forge_status,
                }
                self.assertFalse(ci.needs_jobs_fetch(run))
        self.assertFalse(ci.needs_jobs_fetch(run_record(status="queued", conclusion=None)))

    def test_a_running_run_with_an_early_failed_job_stays_in_progress(self) -> None:
        """(d) Unchanged by the blocked-run rule: a job is still running, so the run may
        yet change. The verdict stays pending ``CI_RUN_IN_PROGRESS``; the
        failed job reaches the reader only as advisory ``ci_progress``."""
        run = {
            **run_record(status="in_progress", conclusion=None),
            "forge_status": "running",
        }
        jobs = self._set_job(
            self._stranded_jobs(), "status", status="in_progress", forge_status="running"
        )

        normalized = ci.with_job_lifecycle(run, jobs)
        evidence = evaluate(normalized, jobs=jobs)

        self.assertFalse(ci.needs_jobs_fetch(run))
        self.assertEqual(normalized, run)
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_RUN_IN_PROGRESS")
        self.assertEqual(ci.derive_verdict(evidence)[0], "pending")

    def test_a_completed_run_with_a_blocked_aggregate_keeps_its_age_window(self) -> None:
        """The blocked-aggregate shape has no ``blocked`` run status, so the blocked-run rule's
        immediate red does not touch it: a fresh run still reads pending."""
        jobs = self._stranded_jobs()
        run = {
            **run_record(conclusion="failure", updated_at="2019-12-31T23:59:30Z"),
            "forge_status": "failure",
        }

        evidence = evaluate(ci.with_job_lifecycle(run, jobs), jobs=jobs)

        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_PENDING")

    # --- the bound cannot depend on job rows ------------------------
    #
    # The window above is measured from job ``completed_at`` values, so a jobs
    # payload with no rows kept the unbounded retry hint. These date the run
    # itself instead: ``evaluate`` still observes at ``OBSERVED_AT``, and it
    # is the run's ``updated_at`` that places it before or after the bound.

    def test_an_empty_jobs_payload_is_pending_while_the_run_is_fresh(
        self,
    ) -> None:
        """A run can answer ``job_ids: []`` beside conclusion
        failure for a few minutes and then produce its c1 row. Thirty seconds
        after that run settled, an empty payload is that window and the
        answer is unchanged."""
        evidence = evaluate(
            run_record(
                conclusion="failure", updated_at="2019-12-31T23:59:30Z"
            ),
            jobs=empty_jobs(),
        )

        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_PENDING")
        self.assertEqual(
            evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )
        self.assertEqual(ci.derive_verdict(evidence)[0], "pending")

        # The bound's own edge, paired with the 601-second case below: 600
        # seconds is still inside it. Together the two fix the constant at
        # exactly ten minutes, which a pair of loose measurements would not --
        # a bound quietly shortened to one minute would satisfy "30 seconds
        # pends, 601 seconds is missing" while calling live windows dead.
        at_the_bound = evaluate(
            run_record(
                conclusion="failure", updated_at="2019-12-31T23:50:00Z"
            ),
            jobs=empty_jobs(),
        )
        self.assertEqual(at_the_bound["reason_code"], "CI_PROFILE_PENDING")

    def test_an_empty_jobs_payload_goes_missing_once_the_run_settles_out(
        self,
    ) -> None:
        """the same payload, 601 seconds after the run settled.

        A terminal run whose jobs listing stays empty has no job row to date,
        so before this the window could never close and every read answered
        CI_PROFILE_PENDING with a 30-second hint forever. Past
        ``EMPTY_JOBS_WINDOW_SECONDS`` the run's own ``updated_at`` closes it,
        and the answer becomes the terminal one.
        """
        evidence = evaluate(
            run_record(
                conclusion="failure", updated_at="2019-12-31T23:49:59Z"
            ),
            jobs=empty_jobs(),
        )

        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_MISSING")
        self.assertIsNone(evidence["retry_after_seconds"])
        self.assertEqual(evidence["job_ids"], [])
        verdict, headline = ci.derive_verdict(evidence)
        self.assertEqual(verdict, "unavailable")
        # The one CI_PROFILE_MISSING headline serves this cause too: the
        # record carries no job count, so the line cannot honestly say
        # "the forge listed no jobs", and the remedy is the same either way.
        self.assertIn("concluded failure", headline)
        self.assertIn("Republish a new head", headline)
        self.assertIn("c1/c2/c3 identity job", headline)
        self.assertIn("CI_PROFILE_MISSING", headline)

    def test_an_empty_jobs_payload_on_a_live_run_is_never_closed_by_time(
        self,
    ) -> None:
        """Elapsed time alone must not be able to end a run that is moving.

        Both halves are asserted because only the second can fail here. A run
        short of ``completed`` is answered by the status stage long before the
        profile branch, whatever its age. The one this bound has to refuse for
        itself is the run that LOOKS terminal:
        ``gate_backend_forgejo._UNRECOGNISED_STATUS`` translates any Forgejo
        status outside its table to ``("completed", "action_required")``, so a
        status meaning "still moving" that the platform has not met yet
        arrives at this branch dressed as a settled run.
        """
        aged = "2019-12-31T23:49:59Z"
        live = evaluate(
            run_record(status="in_progress", conclusion=None, updated_at=aged),
            jobs=empty_jobs(),
        )
        self.assertEqual(live["reason_code"], "CI_RUN_IN_PROGRESS")
        self.assertEqual(
            live["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )
        self.assertEqual(ci.derive_verdict(live)[0], "pending")

        unrecognised = evaluate(
            run_record(conclusion="action_required", updated_at=aged),
            jobs=empty_jobs(),
        )
        self.assertEqual(unrecognised["reason_code"], "CI_PROFILE_PENDING")
        self.assertEqual(
            unrecognised["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )

    def test_an_undated_run_with_an_empty_jobs_payload_stays_pending(
        self,
    ) -> None:
        """No clock is not an expired clock.

        ``updated_at`` is the only field the Forgejo translation carries that
        moves when a run settles, and a record without it cannot be aged. That
        must read as "unknown", never as "old enough": an unreadable timestamp
        turning into a terminal verdict is the failure this whole area exists
        to avoid.
        """
        evidence = evaluate(
            run_record(conclusion="failure", updated_at=None),
            jobs=empty_jobs(),
        )

        self.assertEqual(evidence["reason_code"], "CI_PROFILE_PENDING")
        self.assertEqual(
            evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )

    def test_job_rows_are_dated_by_the_jobs_and_not_by_the_run(self) -> None:
        """The two clocks do not leak into each other.

        The positive control for the materialization-window bound surviving the empty-jobs bound. With job
        rows present the 300-second job clock decides alone: a run that
        settled 30 seconds ago still goes missing when its last job completed
        600 seconds ago, and a run that settled 601 seconds ago stays pending
        while a job completed 30 seconds ago. Without this, dating the empty
        case from the run could quietly have redated the populated one too.
        """
        job_clock_expired = evaluate(
            run_record(
                conclusion="failure", updated_at="2019-12-31T23:59:30Z"
            ),
            jobs=validate_only_jobs(completed_at="2019-12-31T23:50:00Z"),
        )
        self.assertEqual(job_clock_expired["reason_code"], "CI_PROFILE_MISSING")

        job_clock_fresh = evaluate(
            run_record(
                conclusion="failure", updated_at="2019-12-31T23:49:59Z"
            ),
            jobs=validate_only_jobs(completed_at="2019-12-31T23:59:30Z"),
        )
        self.assertEqual(job_clock_fresh["reason_code"], "CI_PROFILE_PENDING")

    def test_not_required_is_not_run(self) -> None:
        evidence = evaluate(run_record(), required_profile=None)
        self.assertEqual(evidence["result"], "NOT_RUN")
        self.assertEqual(evidence["reason_code"], "CI_NOT_ONBOARDED")
        self.assertIsNone(evidence["workflow_run_id"])

    def test_missing_run_is_unavailable(self) -> None:
        evidence = evaluate(None)
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_RUN_MISSING")
        self.assertEqual(
            evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )
        verdict, headline = ci.derive_verdict(evidence)
        self.assertEqual(verdict, "pending")
        self.assertIn("waiting for exact-head run", headline)

    def test_an_unpushed_head_is_named_and_carries_no_retry_hint(self) -> None:
        """A lane whose head is not pushed keeps its open pull request, and its
        record names the condition. Waiting cannot clear it, so no retry is
        offered and the verdict is not ``no_pr``."""
        evidence = evaluate(None, head_pushed=False)
        self.assertEqual(evidence["pull_request"], 1)
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_LANE_HEAD_MISMATCH")
        self.assertIsNone(evidence["retry_after_seconds"])
        verdict, headline = ci.derive_verdict(evidence)
        self.assertEqual(verdict, "unavailable")
        self.assertIn("CI_LANE_HEAD_MISMATCH", headline)

    def test_an_unpushed_head_without_a_pull_request_reads_as_no_pr(self) -> None:
        """A lane that was never published has no pull request, so the verdict
        stays ``no_pr`` while the record still names the unpushed head."""
        evidence = evaluate(None, pull_request=None, head_pushed=False)
        self.assertIsNone(evidence["pull_request"])
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_LANE_HEAD_MISMATCH")
        self.assertIsNone(evidence["retry_after_seconds"])
        verdict, _headline = ci.derive_verdict(evidence)
        self.assertEqual(verdict, "no_pr")

    def test_no_reported_task_row_gap_leaves_the_run_missing(self) -> None:
        """The marker ``False`` says that no exact-head run is waiting for its
        task rows, so the missing run is plainly missing and is retried."""
        evidence = evaluate(None, awaiting_task_rows=False)
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_RUN_MISSING")
        self.assertEqual(evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS)
        self.assertIsNone(evidence["accepted_profile"])

    def test_a_run_without_its_task_rows_is_ambiguous_and_retryable(self) -> None:
        """The marker ``True`` says that an exact-head run exists but its task
        rows are not listed yet. No run is selected, the answer is ambiguous
        rather than missing, and a retry is offered."""
        evidence = evaluate(None, awaiting_task_rows=True)
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_RESULT_AMBIGUOUS")
        self.assertEqual(evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS)
        self.assertIsNone(evidence["accepted_profile"])
        self.assertIsNone(evidence["workflow_run_id"])
        self.assertEqual(evidence["head_sha"], "a" * 40)
        self.assertEqual(ci.derive_verdict(evidence)[0], "pending")

    def test_a_marker_that_is_not_a_boolean_gives_no_retry_hint(self) -> None:
        """Only a boolean can prove a temporary gap. Any other value is
        ambiguous and offers no retry."""
        for marker in (None, 0, 1, "true", [], {}):
            with self.subTest(marker=marker):
                evidence = evaluate(None, awaiting_task_rows=marker)
                self.assertEqual(evidence["result"], "UNAVAILABLE")
                self.assertEqual(evidence["reason_code"], "CI_RESULT_AMBIGUOUS")
                self.assertIsNone(evidence["retry_after_seconds"])
                self.assertIsNone(evidence["accepted_profile"])
                self.assertIsNone(evidence["workflow_run_id"])

    def test_api_failure_is_unavailable(self) -> None:
        evidence = evaluate(None, api_failure=True)
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_API_UNAVAILABLE")

    def test_malformed_response_is_unavailable(self) -> None:
        evidence = evaluate(None, malformed_response=True)
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_RESPONSE_INVALID")

    def test_run_level_cancelled_skipped_timed_out(self) -> None:
        for conclusion, code in (
            ("cancelled", "CI_RUN_CANCELED"),
            ("skipped", "CI_RUN_SKIPPED"),
            ("timed_out", "CI_RUN_TIMED_OUT"),
        ):
            with self.subTest(conclusion=conclusion):
                evidence = evaluate(run_record(conclusion=conclusion))
                self.assertEqual(evidence["result"], "UNAVAILABLE")
                self.assertEqual(evidence["reason_code"], code)

    def test_identity_job_cancelled_and_timed_out(self) -> None:
        run = run_record(conclusion="success")
        cancelled = evaluate(run, jobs=jobs_payload(identity_conclusion="cancelled"))
        self.assertEqual(cancelled["reason_code"], "CI_RUN_CANCELED")
        timed_out = evaluate(run, jobs=jobs_payload(identity_conclusion="timed_out"))
        self.assertEqual(timed_out["reason_code"], "CI_RUN_TIMED_OUT")

    def test_unknown_identity_conclusion_is_response_invalid(self) -> None:
        run = run_record(conclusion="success")
        evidence = evaluate(
            run, jobs=jobs_payload(identity_conclusion="action_required")
        )
        self.assertEqual(evidence["result"], "UNAVAILABLE")
        self.assertEqual(evidence["reason_code"], "CI_RESPONSE_INVALID")

    def test_two_identity_jobs_ran_is_ambiguous(self) -> None:
        run = run_record(conclusion="success")
        second = jobs_payload(identity_job="c2", identity_conclusion="success")
        second_jobs = _list(second["jobs"])
        extra = _dict(second_jobs[3])
        evidence = evaluate(run, jobs=jobs_payload(extra_jobs=[extra]))
        self.assertEqual(evidence["reason_code"], "CI_RESULT_AMBIGUOUS")

    def test_unexpected_run_status_is_response_invalid(self) -> None:
        evidence = evaluate(run_record(status="requested", conclusion=None))
        self.assertEqual(evidence["reason_code"], "CI_RESPONSE_INVALID")


class TrustedWorkflowProofTests(unittest.TestCase):
    """The Forgejo route: each tamper vector fails the trust proof
    closed. (The reusable-workflow vectors -- wrong referenced ref, wrong
    reusable path, duplicate entries -- died with the GitHub profile;
    the file-existence probe is the surviving proof and it is pinned
    below and in ``ForgejoTrustProfileTests``.)"""

    def test_non_pull_request_event_is_untrusted(self) -> None:
        evidence = evaluate(run_record(event="push"))
        self.assertEqual(evidence["reason_code"], "CI_WORKFLOW_UNTRUSTED")

    def test_launcher_path_swap_is_untrusted(self) -> None:
        evidence = evaluate(run_record(path=".github/workflows/evil.yml"))
        self.assertEqual(evidence["reason_code"], "CI_WORKFLOW_UNTRUSTED")

    def test_launcher_file_missing_is_untrusted(self) -> None:
        evidence = evaluate(run_record(), launcher_file_exists=False)
        self.assertEqual(evidence["reason_code"], "CI_WORKFLOW_UNTRUSTED")

    def test_probe_not_performed_fails_closed(self) -> None:
        evidence = evaluate(run_record(), launcher_file_exists=None)
        self.assertEqual(evidence["reason_code"], "CI_WORKFLOW_UNTRUSTED")


# --- the Forgejo trust profile ----------------------------------------------
#
# THE PROPERTY, and it is the same one on every forge: a pull request must
# not be able to weaken the CI that judges it. The GitHub
# route (a reusable workflow pinned to the base ref, reported in
# ``referenced_workflows``) does not apply to Forgejo. Forgejo
# emits that field on no endpoint, and its launcher runs on
# ``pull_request_target``, which is DEFINED to load the workflow file from
# the base ref before any job exists — so the surviving proof is the
# launcher's file-existence at the base commit, and the event/path
# comparisons. There is exactly one profile now; a caller that forgets to
# name it measures the Forgejo route by default, which is the route every
# operational lane uses.


class ForgejoTrustProfileTests(unittest.TestCase):
    """The Forgejo route: `pull_request_target` from the base ref.

    Each test states which single fact it moves away from the trusted Forgejo
    shape, because "untrusted" is the answer to almost every input and a test
    that does not name its one variable proves nothing about which check
    refused.
    """

    def test_a_forgejo_shaped_run_reaches_a_real_verdict(self) -> None:
        """The false negative the profile exists to remove.

        Before the profile, every Forgejo run refused ``CI_WORKFLOW_UNTRUSTED``
        on the event alone. This is the positive control for the whole class:
        without it, the eight refusals below would all still pass against an
        evaluator that refused everything, which is exactly the shape of a
        check that cannot fail.
        """
        evidence = evaluate(
            run_record(), trust_profile=ci.FORGEJO_TRUST_PROFILE
        )
        self.assertEqual(evidence["result"], "PASS")
        self.assertIsNone(evidence["reason_code"])
        self.assertEqual(evidence["workflow_path"], FORGEJO_LAUNCHER)
        # The GitHub-only field is empty rather than invented: there is no
        # resolved reusable SHA on Forgejo, and reporting one would be a
        # claim about a resolution that never happened.
        self.assertIsNone(evidence["trusted_workflow_ref"])

    def test_another_forges_event_is_untrusted_under_the_forgejo_profile(self) -> None:
        """The events are not interchangeable in EITHER direction.

        ``pull_request`` is GitHub's trusted event and is the natural mistake:
        a Forgejo run really can be triggered by it, and on Forgejo that event
        takes the workflow file from the pull request's own head -- the exact
        shape the rule exists to forbid. It has to refuse here even though the
        very same value is the trusted one one profile over.
        """
        for event in ("pull_request", "push", "workflow_dispatch", "schedule"):
            with self.subTest(event=event):
                evidence = evaluate(
                    run_record(event=event),
                    trust_profile=ci.FORGEJO_TRUST_PROFILE,
                )
                self.assertEqual(evidence["reason_code"], "CI_WORKFLOW_UNTRUSTED")

    def test_the_github_launcher_path_is_untrusted_under_the_forgejo_profile(
        self,
    ) -> None:
        """The paths are not interchangeable either. A run whose event is
        right but whose launcher lives in the other forge's directory is not
        the workflow this profile vouches for."""
        evidence = evaluate(
            run_record(path=TRUSTED_LAUNCHER),
            trust_profile=ci.FORGEJO_TRUST_PROFILE,
        )
        self.assertEqual(evidence["reason_code"], "CI_WORKFLOW_UNTRUSTED")

    def test_a_sibling_forgejo_workflow_is_untrusted(self) -> None:
        """The check is the exact launcher, not the directory.

        A pull request can add any file it likes under ``.forgejo/workflows/``,
        so a prefix match would let it supply its own judge; ``checks.yml`` is
        the only file the profile names.
        """
        for path in (
            ".forgejo/workflows/evil.yml",
            ".forgejo/workflows/checks.yaml",
            ".forgejo/workflows/checks.yml.bak",
        ):
            with self.subTest(path=path):
                evidence = evaluate(
                    run_record(path=path),
                    trust_profile=ci.FORGEJO_TRUST_PROFILE,
                )
                self.assertEqual(evidence["reason_code"], "CI_WORKFLOW_UNTRUSTED")

    def test_the_file_probe_gates_the_forgejo_profile(self) -> None:
        """Dropping the reusable-ref check does not drop the file proof.

        False means the probe answered "no such file"; None means no probe was
        made, and both refuse -- an unproven trust claim is not a weaker one,
        it is no claim at all.
        """
        for probe in (False, None):
            with self.subTest(launcher_file_exists=probe):
                evidence = evaluate(
                    run_record(),
                    trust_profile=ci.FORGEJO_TRUST_PROFILE,
                    launcher_file_exists=probe,
                )
                self.assertEqual(evidence["reason_code"], "CI_WORKFLOW_UNTRUSTED")

    def test_the_default_profile_measures_the_forgejo_route(self) -> None:
        """The default value is safe because it measures the right route.

        ``evaluate_evidence``'s ``trust_profile`` defaults to the Forgejo
        profile (the one operational route now that the GitHub
        backend is removed). A caller that forgets to pass one therefore measures a
        Forgejo run against the Forgejo route -- and a GitHub-shaped run
        (the other forge's event or launcher directory) still refuses.
        Asserted with the argument OMITTED, because the omission is the
        mistake that will actually happen.
        """
        defaulted = evaluate(run_record())
        self.assertEqual(defaulted["result"], "PASS")
        defaulted_wrong_event = evaluate(run_record(event="pull_request"))
        self.assertEqual(defaulted_wrong_event["reason_code"], "CI_WORKFLOW_UNTRUSTED")
        defaulted_wrong_path = evaluate(run_record(path=TRUSTED_LAUNCHER))
        self.assertEqual(defaulted_wrong_path["reason_code"], "CI_WORKFLOW_UNTRUSTED")

    def test_each_profile_pins_its_own_route(self) -> None:
        """The two field values, restated rather than imported.

        A test that reads the values it checks passes for any values, and each
        of these is one edit away from silently disarming a check above: the
        event and the path decide what is accepted.
        """
        self.assertEqual(
            ci.FORGEJO_TRUST_PROFILE,
            ci.TrustProfile(
                event="pull_request_target",
                launcher_path=".forgejo/workflows/checks.yml",
            ),
        )
        self.assertEqual(ci.FORGEJO_LAUNCHER_PATH, ".forgejo/workflows/checks.yml")


# --- the profile-aware identity proof ---------------------------------------
#
# The last of the three trust proofs to become profile-aware. It asks: did
# the job that reports this profile's result really come from the trusted
# workflow, in the run just proved trusted?
#
# GitHub answers with `workflow_name == reusable`: the job names the
# reusable workflow it ran inside, so a tampered launcher's job cannot claim
# it. Forgejo has no reusable workflow -- there is no second file for a job to
# name -- so demanding that name would refuse every run on the forge, which is
# a false negative rather than a safe default. What answers there instead is
# the chain already proved: `pull_request_target` bound the launcher to the
# base ref, the probe proved that launcher present at the base commit, and run
# membership proves the job is that launcher's.
#
# One link shorter, one fewer FILE to bind to. The tests below exist to keep
# "shorter" from becoming "weaker": run membership is required, and there is
# no reusable-name check beside it -- Forgejo has no second file for a job
# to name, so the chain above is the whole proof.


def jobs_payload(
    *,
    run_id: int = 7001,
    name: str = "c1",
    conclusion: str = "success",
    workflow_name: str | None = None,
    suites_conclusion: str = "success",
    identity_job: str = "c1",
    identity_conclusion: str = "success",
    identity_failed_steps: list[dict[str, object]] | None = None,
    extra_jobs: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    """The jobs envelope in the documented REST shape (six jobs per run).

    No job carries ``workflow_name`` by default -- Forgejo's jobs
    endpoint reports none and ``_translated_job`` invents none. The identity
    job carries one only when a caller supplies it (the field-is-ignored
    tests); the GitHub reusable-name mechanism that gave every job
    ``workflow_name: reusable`` does not apply to Forgejo.

    ``run_id`` defaults to ``run_record``'s own id so the identity job
    belongs to the run by default, which is what makes "belongs to a
    DIFFERENT run" an explicit, visible argument at every call site that
    wants it. ``name`` and ``conclusion`` are the new-profile spellings of
    the identity job's name and conclusion; ``identity_job`` and
    ``identity_conclusion`` are the original spellings and mean the same
    fields.
    """
    skipped2: dict[str, object] = {
        "id": 100,
        "run_id": run_id,
        "name": "c2",
        "status": "completed",
        "conclusion": "skipped",
        "head_sha": "a" * 40,
        "started_at": "2020-01-01T00:00:00Z",
        "completed_at": "2020-01-01T00:00:00Z",
        "steps": [],
    }
    skipped3 = dict(skipped2, id=101, name="c3")
    identity: dict[str, object] = {
        "id": 200,
        "run_id": run_id,
        "name": identity_job if name == "c1" else name,
        "status": "completed",
        "conclusion": (
            identity_conclusion if conclusion == "success" else conclusion
        ),
        "head_sha": "a" * 40,
        "started_at": "2020-01-01T00:00:00Z",
        "completed_at": "2020-01-01T00:00:00Z",
        "steps": identity_failed_steps
        if identity_failed_steps is not None
        else [
            {
                "name": "Require both check jobs to have succeeded",
                "number": 1,
                "status": "completed",
                "conclusion": (
                    identity_conclusion if conclusion == "success" else conclusion
                ),
            }
        ],
    }
    if workflow_name is not None:
        identity["workflow_name"] = workflow_name
    suites: dict[str, object] = {
        "id": 300,
        "run_id": run_id,
        "name": "suites",
        "status": "completed",
        "conclusion": suites_conclusion,
        "head_sha": "a" * 40,
        "started_at": "2020-01-01T00:00:00Z",
        "completed_at": "2020-01-01T00:00:00Z",
        "steps": [
            {
                "name": "Checks (profile c1)",
                "number": 1,
                "status": "completed",
                "conclusion": suites_conclusion,
            }
        ],
    }
    leaf_job: dict[str, object] = {
        "id": 400,
        "run_id": run_id,
        "name": "leaf-test",
        "status": "completed",
        "conclusion": "success",
        "head_sha": "a" * 40,
        "started_at": "2020-01-01T00:00:00Z",
        "completed_at": "2020-01-01T00:00:00Z",
        "steps": [
            {
                "name": "Full check (profile c1)",
                "number": 1,
                "status": "completed",
                "conclusion": "success",
            }
        ],
    }
    status_job: dict[str, object] = {
        "id": 500,
        "run_id": run_id,
        "name": "status",
        "status": "completed",
        "conclusion": "success",
        "head_sha": "a" * 40,
        "started_at": "2020-01-01T00:00:00Z",
        "completed_at": "2020-01-01T00:00:00Z",
        "steps": [
            {
                "name": "Publish combined status",
                "number": 1,
                "status": "completed",
                "conclusion": "success",
            }
        ],
    }
    jobs: list[dict[str, object]] = [
        suites,
        leaf_job,
        status_job,
        identity,
        skipped2,
        skipped3,
    ]
    if extra_jobs:
        jobs.extend(extra_jobs)
    return {"total_count": len(jobs), "jobs": jobs}


def empty_jobs() -> dict[str, object]:
    """The jobs envelope the empty-jobs hole was found on: no rows at all.

    `/actions/runs/{id}/jobs` answers this while the forge has registered no
    job for the run yet. A run can hold it beside ``conclusion: failure`` for
    a few minutes and then produce its c1 row; whether it can be
    permanent is unproven, which is why the bound applied to it is taken from
    the run rather than from a job row that may never arrive.

    A function rather than a module constant: the evaluator only reads this
    envelope, but a shared mutable fixture is one careless test away from
    carrying state between cases.
    """
    return {"total_count": 0, "jobs": []}


def validate_only_jobs(
    *, completed_at: str, run_id: int = 7001
) -> dict[str, object]:
    """The jobs envelope for the materialization-window case: ONE job, and it is not a
    profile job.

    A run can be judged by a workflow revision whose
    only job is named ``validate``. No c1/c2/c3 row belongs to that run and
    none ever will, which is the case the materialization window had no end
    for.

    Built from ``jobs_payload``'s own row rather than a second literal, so
    the fields the provider actually reads -- ``run_id``, ``name``,
    ``status``, ``conclusion``, ``completed_at`` -- stay the ones every other
    test in this file exercises.
    """
    template = _dict(_list(jobs_payload(run_id=run_id)["jobs"])[0])
    return {
        "total_count": 1,
        "jobs": [
            dict(
                template,
                id=900,
                name="validate",
                conclusion="failure",
                started_at=completed_at,
                completed_at=completed_at,
            )
        ],
    }


class ProfileAwareIdentityProofTests(unittest.TestCase):
    """Which jobs count as identity evidence, per profile."""

    def test_a_forgejo_job_with_no_workflow_name_is_identity_evidence(self) -> None:
        """The positive control, and the gap this closed.

        Without it every refusal below would pass against an identity proof
        that accepted nothing -- the shape of a check that cannot succeed,
        which is how the Forgejo path sat on ``CI_PROFILE_MISSING``.
        """
        evidence = evaluate(
            run_record(),
            trust_profile=ci.FORGEJO_TRUST_PROFILE,
            jobs=jobs_payload(),
        )
        self.assertEqual(evidence["result"], "PASS")
        self.assertEqual(evidence["accepted_profile"], "checks/c1")

    def test_a_job_from_another_run_is_not_identity_evidence(self) -> None:
        """THE ONE THE RUN BINDING CARRIES. A job named ``c1`` somewhere is not
        evidence about this pull request.

        With ``workflow_name`` gone on Forgejo, membership of the proved run is
        what remains, so a job belonging to a different run must not satisfy
        it. Otherwise any green ``c1`` anywhere in the repository -- a run of
        main, an unrelated pull request -- would answer for this one.
        """
        for foreign in (42, 41, 0, -1):
            with self.subTest(run_id=foreign):
                evidence = evaluate(
                    run_record(),
                    trust_profile=ci.FORGEJO_TRUST_PROFILE,
                    jobs=jobs_payload(run_id=foreign),
                )
                self.assertEqual(evidence["reason_code"], "CI_PROFILE_MISSING")

    def test_run_membership_is_required_even_with_a_workflow_name(self) -> None:
        """``workflow_name`` (when a payload carries one) proves which
        WORKFLOW a job came from; it says nothing about which RUN. A jobs
        envelope for the wrong run -- a backend bug, a cached response --
        would otherwise satisfy the proof with a perfectly correct name.
        """
        jobs = jobs_payload()
        for job in _list(jobs["jobs"]):
            _dict(job)["run_id"] = 999
        evidence = evaluate(run_record(), jobs=jobs)
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_MISSING")

    def test_the_forgejo_profile_ignores_a_workflow_name_rather_than_requiring_it(
        self,
    ) -> None:
        """On a forge with no reusable workflow the field is not evidence.

        Forgejo reports none, so nothing should depend on its value either way:
        a job carrying some other workflow's name is still that run's job. This
        pins that the check is SKIPPED there rather than inverted into a
        different requirement nobody can satisfy.
        """
        evidence = evaluate(
            run_record(),
            trust_profile=ci.FORGEJO_TRUST_PROFILE,
            jobs=jobs_payload(workflow_name="something-else"),
        )
        self.assertEqual(evidence["result"], "PASS")

    def test_a_run_with_no_usable_id_proves_no_membership(self) -> None:
        """Fail closed when the run cannot own anything.

        ``run_id`` is compared for equality, so a run whose ``id`` is missing
        would match a job whose ``run_id`` is also missing -- None equalling
        None, read as membership. That is the fail-open direction and it is
        checked for explicitly.
        """
        run = run_record()
        del run["id"]
        jobs = jobs_payload()
        del _dict(_list(jobs["jobs"])[0])["run_id"]
        evidence = evaluate(
            run, trust_profile=ci.FORGEJO_TRUST_PROFILE, jobs=jobs
        )
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_MISSING")

    def test_the_identity_proof_still_reads_the_job_conclusion(self) -> None:
        """Membership admits a job to the proof; it does not pass it.

        A failed ``c1`` belonging to the right run is still a failure, and a
        skipped one is still no observation. Without this, "belongs to the run"
        could be mistaken for the whole test.
        """
        failed = evaluate(
            run_record(conclusion="failure"),
            trust_profile=ci.FORGEJO_TRUST_PROFILE,
            jobs=jobs_payload(conclusion="failure"),
        )
        self.assertEqual(failed["result"], "FAIL")
        self.assertEqual(failed["reason_code"], "CI_RUN_FAILED")
        skipped = evaluate(
            run_record(),
            trust_profile=ci.FORGEJO_TRUST_PROFILE,
            jobs=jobs_payload(conclusion="skipped"),
        )
        self.assertEqual(skipped["reason_code"], "CI_PROFILE_MISSING")

    def test_an_unrelated_job_name_waits_for_the_identity_job(self) -> None:
        """Membership plus a name outside ``c1``/``c2``/``c3`` is not identity.

        The suites and status jobs belong to the run too; only the profile jobs
        report a profile's verdict. Forgejo may list those upstream jobs before
        the dependent profile row, so their presence is not terminal absence.
        """
        evidence = evaluate(
            run_record(),
            trust_profile=ci.FORGEJO_TRUST_PROFILE,
            jobs=jobs_payload(name="suites"),
        )
        self.assertEqual(evidence["reason_code"], "CI_PROFILE_PENDING")
        self.assertEqual(
            evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS
        )


class BaseHeadBindingTests(unittest.TestCase):
    """Both sides of the integration boundary are exact."""

    def test_base_movement_is_base_stale(self) -> None:
        run = run_record()
        _set_pr_base_sha(run, "old" + "b" * 37)
        evidence = evaluate(run)
        self.assertEqual(evidence["reason_code"], "CI_BASE_STALE")
        # A selection race, not a verdict: the next poll legitimately
        # settles, so the caller gets a bounded retry hint.
        self.assertEqual(evidence["retry_after_seconds"], ci.RETRY_STALE_SECONDS)

    def test_head_movement_is_head_stale(self) -> None:
        run = run_record()
        _set_pr_head_sha(run, "a" * 40)
        evidence = evaluate(run_record(head_sha="new" + "a" * 37))
        self.assertEqual(evidence["reason_code"], "CI_HEAD_STALE")
        self.assertEqual(evidence["retry_after_seconds"], ci.RETRY_STALE_SECONDS)

    def test_missing_pr_record_is_ambiguous(self) -> None:
        evidence = evaluate(run_record(pull_requests=[]))
        self.assertEqual(evidence["reason_code"], "CI_RESULT_AMBIGUOUS")

    def test_two_pr_records_are_ambiguous(self) -> None:
        record = run_record()
        prs = _list(record["pull_requests"])
        evidence = evaluate(run_record(pull_requests=[_dict(prs[0]), _dict(prs[0])]))
        self.assertEqual(evidence["reason_code"], "CI_RESULT_AMBIGUOUS")

    def test_pr_record_head_sha_mismatch_is_response_invalid(self) -> None:
        run = run_record()
        _set_pr_head_sha(run, "z" * 40)
        evidence = evaluate(run)
        self.assertEqual(evidence["reason_code"], "CI_RESPONSE_INVALID")
        self.assertEqual(evidence["retry_after_seconds"], ci.RETRY_STALE_SECONDS)

    def test_in_flight_with_missing_head_field_is_in_progress_not_stale(self) -> None:
        # An in-flight run whose head_sha field has not been populated yet
        # must be classified by its status (wait, bounded) — never by the
        # identity checks, which would misread the empty field as a stale or
        # internally-inconsistent run and refuse with no retry hint.
        run = run_record(status="in_progress", conclusion=None)
        del run["head_sha"]
        evidence = evaluate(run)
        self.assertEqual(evidence["reason_code"], "CI_RUN_IN_PROGRESS")
        self.assertEqual(evidence["retry_after_seconds"], ci.RETRY_IN_PROGRESS_SECONDS)

    def test_run_binds_the_exact_base_and_head_in_pass(self) -> None:
        evidence = evaluate(run_record())
        self.assertEqual(evidence["base_sha"], "b" * 40)
        self.assertEqual(evidence["head_sha"], "a" * 40)
        self.assertEqual(evidence["pull_request"], 1)


class RunSelectionTests(unittest.TestCase):
    def test_newest_run_wins(self) -> None:
        runs = [run_record(run_id=10), run_record(run_id=30), run_record(run_id=20)]
        newest = ci.select_newest_run(runs)
        self.assertIsNotNone(newest)
        assert newest is not None
        self.assertEqual(newest["id"], 30)

    def test_terminal_run_beats_newer_in_flight(self) -> None:
        # The churn this exists for: a re-trigger starts a newer run for the
        # SAME head while an older one is already settled. The settled
        # verdict is proof for that head; selection must not discard it for
        # a run that has not reached a verdict.
        runs = [
            run_record(run_id=10),
            run_record(run_id=30, status="in_progress", conclusion=None),
        ]
        selected = ci.select_newest_run(runs)
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected["id"], 10)

    def test_head_filter_excludes_other_heads(self) -> None:
        # Forgejo /actions/tasks serves the WHOLE repository. A run for a
        # different head must never be selected: the evaluator would refuse
        # it with CI_HEAD_STALE anyway, and refusing at selection keeps the
        # reason codes about the lane's own run.
        runs = [
            run_record(run_id=10),
            run_record(run_id=20, head_sha="z" * 40),
            run_record(run_id=30, head_sha="z" * 40, status="in_progress", conclusion=None),
        ]
        selected = ci.select_newest_run(runs, head_sha="a" * 40)
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected["id"], 10)

    def test_head_filter_with_no_match_returns_none(self) -> None:
        runs = [run_record(run_id=10, head_sha="z" * 40)]
        self.assertIsNone(ci.select_newest_run(runs, head_sha="a" * 40))

    def test_head_filter_still_prefers_terminal(self) -> None:
        runs = [
            run_record(run_id=10, status="in_progress", conclusion=None),
            run_record(run_id=20),
        ]
        selected = ci.select_newest_run(runs, head_sha="a" * 40)
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected["id"], 20)

    def test_non_dict_entries_are_skipped(self) -> None:
        runs = ["garbage", run_record(run_id=5)]
        newest = ci.select_newest_run(runs)
        self.assertIsNotNone(newest)
        assert newest is not None
        self.assertEqual(newest["id"], 5)

    def test_empty_and_non_list_answer_none(self) -> None:
        self.assertIsNone(ci.select_newest_run([]))
        self.assertIsNone(ci.select_newest_run("not a list"))

    def test_in_progress_beats_newer_completed_skipped(self) -> None:
        # the closed-event run for the same head completes (all
        # jobs skipped) with a newer id before the real PR run finishes.
        # The still-running run must win, not the newer skipped one.
        runs = [
            run_record(run_id=10, status="in_progress", conclusion=None),
            run_record(run_id=30, status="completed", conclusion="skipped"),
        ]
        selected = ci.select_newest_run(runs)
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected["id"], 10)

    def test_in_progress_beats_newer_completed_cancelled(self) -> None:
        runs = [
            run_record(run_id=10, status="in_progress", conclusion=None),
            run_record(run_id=30, status="completed", conclusion="cancelled"),
        ]
        selected = ci.select_newest_run(runs)
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected["id"], 10)

    def test_terminal_failure_still_beats_in_progress(self) -> None:
        runs = [
            run_record(run_id=10, status="in_progress", conclusion=None),
            run_record(run_id=30, status="completed", conclusion="failure"),
        ]
        selected = ci.select_newest_run(runs)
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected["id"], 30)

    def test_skipped_only_run_is_returned_as_fallback(self) -> None:
        runs = [run_record(run_id=10, status="completed", conclusion="skipped")]
        selected = ci.select_newest_run(runs)
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected["id"], 10)

    def test_selection_metadata_names_candidates_and_terminal(self) -> None:
        runs = [
            run_record(run_id=10),
            run_record(run_id=30, status="in_progress", conclusion=None),
        ]
        meta = ci.selection_metadata(runs, head_sha="a" * 40, run=run_record(run_id=10))
        self.assertEqual(meta["candidate_run_ids"], [10, 30])
        self.assertEqual(meta["selected_run_id"], 10)
        # Advisory for a waiting caller: an earlier run for this exact head
        # already reached a terminal conclusion.
        self.assertEqual(meta["terminal_candidate_run_id"], 10)
        self.assertEqual(meta["terminal_candidate_conclusion"], "success")

    def test_selection_metadata_head_filters_and_omits_terminal_when_none(self) -> None:
        runs = [
            run_record(run_id=10, head_sha="z" * 40),
            run_record(run_id=30, status="in_progress", conclusion=None),
        ]
        meta = ci.selection_metadata(runs, head_sha="a" * 40, run=None)
        self.assertEqual(meta["candidate_run_ids"], [30])
        self.assertIsNone(meta["selected_run_id"])
        self.assertNotIn("terminal_candidate_run_id", meta)


class RedactionTests(unittest.TestCase):
    """Deterministic secret-pattern redaction + escape stripping."""

    def test_redaction_is_deterministic(self) -> None:
        log = "token ghp_%s seen\n" % ("A" * 36)
        first = ci.sanitize_and_redact(log)
        second = ci.sanitize_and_redact(log)
        self.assertEqual(first, second)
        self.assertNotIn("ghp_", first[0])

    def test_github_token_shapes_are_redacted(self) -> None:
        for token in (
            "ghp_" + "A" * 36,
            "gho_" + "B" * 36,
            "ghu_" + "C" * 36,
            "ghs_" + "D" * 36,
            "ghr_" + "E" * 36,
            "github_pat_" + "F" * 82,
        ):
            with self.subTest(prefix=token[:4]):
                text, count = ci.sanitize_and_redact(f"prefix {token} suffix")
                self.assertNotIn(token, text)
                self.assertNotIn("ghp_", text)
                self.assertIn(ci._REDACTION_MARKER, text)
                self.assertEqual(count, 1)

    def test_pem_private_keys_are_redacted(self) -> None:
        # The header literal is split so repo-wide secret scanners (whose
        # patterns include PEM private-key headers) never see a contiguous
        # header; the redaction regex still matches the reconstructed string.
        key = (
            "-----BEGIN OPENSSH " + "PRIVATE KEY-----\n"
            "b3BlbnNzaC1rZXktdjEAAAAABG5vbmU=\n"
            "-----END OPENSSH PRIVATE KEY-----\n"
        )
        text, count = ci.sanitize_and_redact(key)
        self.assertNotIn("PRIVATE KEY", text)
        self.assertEqual(count, 1)

    def test_url_credentials_are_redacted(self) -> None:
        text, count = ci.sanitize_and_redact(
            "clone https://user:secret@github.com/x.git"
        )
        self.assertIn("https://", text)
        self.assertNotIn("secret", text)
        self.assertEqual(count, 1)

    def test_ansi_escapes_and_control_characters_are_stripped(self) -> None:
        log = "\x1b[31mred\x1b[0m\x00\x01plain\tsummary\n"
        text, _count = ci.sanitize_and_redact(log)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\x00", text)
        self.assertNotIn("\x01", text)
        self.assertIn("\t", text)
        self.assertIn("\n", text)
        self.assertIn("plain", text)

    def test_redaction_count_is_per_match(self) -> None:
        log = "a ghp_%s and ghp_%s\n" % ("A" * 36, "B" * 36)  # noqa: UP031
        _text, count = ci.sanitize_and_redact(log)
        self.assertEqual(count, 2)


def _failed_job_names(record: dict[str, object]) -> set[str]:
    names: set[str] = set()
    for entry in _list(record["failed_jobs"]):
        name = _dict(entry)["job_name"]
        names.add(_str(name))
    return names


def _all_excerpts(record: dict[str, object]) -> list[str]:
    excerpts: list[str] = []
    for entry in _list(record["failed_jobs"]):
        for step in _list(_dict(entry)["failed_steps"]):
            excerpt = _dict(step).get("excerpt")
            if isinstance(excerpt, str):
                excerpts.append(excerpt)
    return excerpts


class FailureEvidenceTests(unittest.TestCase):
    """Failed jobs/steps only, 20,000-byte cap, no raw text."""

    def _evidence(
        self,
        log_texts: dict[int, str | None] | None = None,
        jobs: dict[str, object] | None = None,
    ) -> dict[str, object]:
        run = run_record(conclusion="failure")
        return ci.build_failure_evidence(
            repository="test/repo",
            pull_request=1,
            base_sha="b" * 40,
            head_sha="a" * 40,
            run=run,
            # The real workflow's identity job fails whenever a needed job
            # failed (its step asserts both results), so the fixture models
            # the cascade: suites and the identity job both failed.
            jobs=jobs
            if jobs is not None
            else jobs_payload(
                suites_conclusion="failure", identity_conclusion="failure"
            ),
            log_texts=log_texts if log_texts is not None else {},
            observed_at="2020-01-01T00:00:00Z",
        )

    def test_failed_jobs_and_steps_only(self) -> None:
        record = self._evidence()
        names = _failed_job_names(record)
        # suites failed (identity conclusion failure cascades) and the
        # identity job failed; skipped and green jobs never appear.
        self.assertIn("suites", names)
        self.assertIn("c1", names)
        self.assertNotIn("status", names)
        self.assertNotIn("leaf-test", names)

    def test_cancelled_jobs_are_not_failure_evidence(self) -> None:
        jobs = jobs_payload(identity_conclusion="failure")
        _list(jobs["jobs"]).append(
            {
                "id": 600,
                "run_id": 7001,
                "name": "suites2",
                "workflow_name": "reusable",
                "status": "completed",
                "conclusion": "cancelled",
                "head_sha": "a" * 40,
                "started_at": "2020-01-01T00:00:00Z",
                "completed_at": "2020-01-01T00:00:00Z",
                "steps": [],
            }
        )
        record = self._evidence(jobs=jobs)
        self.assertNotIn("suites2", _failed_job_names(record))

    def test_deterministic_job_and_step_order(self) -> None:
        record = self._evidence()
        ids = [_int(_dict(job)["job_id"]) for job in _list(record["failed_jobs"])]
        self.assertEqual(ids, sorted(ids))
        for job in _list(record["failed_jobs"]):
            steps = [
                _str(_dict(step)["step_name"])
                for step in _list(_dict(job)["failed_steps"])
            ]
            self.assertEqual(steps, sorted(steps))

    def test_the_byte_cap_binds_the_response(self) -> None:
        huge = "x" * 100_000
        record = self._evidence(log_texts={300: huge, 200: huge})
        self.assertLessEqual(
            _int(record["bytes_returned"]), ci.FAILURE_EVIDENCE_MAX_BYTES
        )
        self.assertIs(record["truncated"], True)
        self.assertEqual(_int(record["bytes_returned"]), ci.FAILURE_EVIDENCE_MAX_BYTES)

    def test_small_logs_are_not_truncated(self) -> None:
        small = "y" * 100
        record = self._evidence(log_texts={300: small})
        self.assertIs(record["truncated"], False)
        self.assertEqual(_int(record["bytes_returned"]), 100)

    def test_excerpts_are_redacted(self) -> None:
        log = "step failed: token ghp_%s\n" % ("A" * 36)
        record = self._evidence(log_texts={300: log})
        excerpts = _all_excerpts(record)
        self.assertTrue(excerpts)
        self.assertNotIn("ghp_", "".join(excerpts))
        self.assertGreater(_int(record["redaction_count"]), 0)

    def test_missing_log_yields_no_excerpt_not_a_failure(self) -> None:
        record = self._evidence(log_texts={300: None})
        self.assertEqual(_all_excerpts(record), [])
        unavailable = [
            _dict(job)
            for job in _list(record["failed_jobs"])
            if _dict(job)["job_id"] == 300
        ]
        self.assertEqual(len(unavailable), 1)
        self.assertIs(unavailable[0]["log_available"], False)

    def test_no_failed_jobs_is_an_empty_truthful_record(self) -> None:
        green_jobs = jobs_payload(identity_conclusion="success")
        record = ci.build_failure_evidence(
            repository="test/repo",
            pull_request=1,
            base_sha="b" * 40,
            head_sha="a" * 40,
            run=run_record(),
            jobs=green_jobs,
            log_texts={},
            observed_at="2020-01-01T00:00:00Z",
        )
        self.assertEqual(record["failed_jobs"], [])
        self.assertIs(record["truncated"], False)
        self.assertEqual(_int(record["bytes_returned"]), 0)

    def test_the_record_is_stamped_with_the_failure_schema(self) -> None:
        """The record carries the schema constant of the failure module, and its
        value is ``ci-failure.v1``."""
        schema = self._evidence()["schema"]
        self.assertEqual(schema, failure_excerpt.CI_FAILURE_SCHEMA)
        self.assertEqual(schema, "ci-failure.v1")


if __name__ == "__main__":
    unittest.main()
