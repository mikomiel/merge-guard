# CI evidence

`merge_guard/evidence.py` answers one question: does this workflow run prove this
commit of a pull request? It is a library. No command of merge-guard calls it yet,
and the gate does not use it: the gate reads the required checks, as
[cli.md](cli.md) says.

The functions are pure. Your program reads the forge and passes the answers in. The
file imports only the standard library, so you can load it from a vendored release by
its path.

## Judge a head

1. List the runs of the head, and give them to `select_newest_run` with the head, the
   event, the workflow path and the pull request. A run that does not match is left
   out. When no run is left, go to step 3 with None as the run.
2. When `needs_jobs_fetch` is true for the run, read its jobs, and give both to
   `with_job_lifecycle`. It returns the run with the state that its jobs prove. Pass
   the jobs of this run only: `with_job_lifecycle` reads every job in the answer.
3. Give the run and its jobs to `evaluate_evidence`, with the identity to prove. It
   returns the record.
4. When the code is `CI_PROFILE_INSUFFICIENT`, ask `newer_run_in_flight` for a newer
   run of the same head. If there is one, judge that run.

`selection_metadata` lists the runs that were seen, for a log. It decides nothing.

`job_profiles` maps the name of each identity job to the profile that it proves,
strongest first. A stronger profile is enough for a weaker one. Exactly one identity
job may run in a workflow run.

## The record

The record has the schema `ci-evidence.v1`. `result` has one of four values:

| Result | Meaning |
| --- | --- |
| `PASS` | The identity job of the trusted workflow succeeded for this pull request, base and head |
| `FAIL` | CI ran for this commit and failed |
| `NOT_RUN` | No profile is required, so there is nothing to prove |
| `UNAVAILABLE` | Nothing is proven. Read again when `retry_after_seconds` has a number. Without a number, waiting does not help |

Only `PASS` is evidence. Treat each other result, and a result that you do not know,
as no evidence.

`derive_verdict` gives one word of the record for a status line: `green`, `red`,
`no_run`, `pending` (read again), `unavailable`, or `no_pr` when the record names no pull
request. Only `green` is evidence.

## Reason codes

`reason_code` is null for `PASS`. A code is never renamed and never reused.

| Code | Cause | Next action |
| --- | --- | --- |
| `CI_NOT_ONBOARDED` | The caller names no required profile | Give a profile if the repository has CI |
| `CI_API_UNAVAILABLE` | The caller could not read the forge | Read again later |
| `CI_RESPONSE_INVALID` | An answer of the forge has a missing or unknown value | Look at the run. With a retry hint, read again first |
| `CI_LANE_HEAD_MISMATCH` | The forge does not have this head | Push the head |
| `CI_RUN_MISSING` | There is no run to judge: the forge lists none for the head, or none that matches the event, path and pull request of step 1 | Read again. If it repeats, check that the workflow runs for this event and pull request |
| `CI_RUN_QUEUED` | The run waits for a runner | Read again |
| `CI_RUN_IN_PROGRESS` | The run did not end | Read again |
| `CI_RUN_CANCELED` | The run or its identity job was cancelled | Run CI again |
| `CI_RUN_SKIPPED` | The run was skipped | Check the conditions of the workflow |
| `CI_RUN_TIMED_OUT` | The run or its identity job reached its time limit | Find the slow step, then run CI again |
| `CI_RUN_FAILED` | The identity job failed, or a failed job keeps it from a start | Read the log of the failed job |
| `CI_HEAD_STALE` | The run is for another head | Read again. If it repeats, start CI for the current head |
| `CI_BASE_STALE` | The run is for another base commit | Read again. If it repeats, update the branch or start CI again |
| `CI_PULL_REQUEST_MISMATCH` | The run is for another pull request | Select the run of this pull request |
| `CI_WORKFLOW_UNTRUSTED` | The run has another event or workflow file, or nobody proved that the file exists at the trusted commit | Check the trusted event and path that you pass in |
| `CI_PROFILE_PENDING` | The identity job is not listed yet, or it did not end | Read again |
| `CI_PROFILE_MISSING` | The run ended, and no identity job ran | Check the names in `job_profiles` against the workflow |
| `CI_PROFILE_INSUFFICIENT` | The profile that ran is weaker than the required one | Look for a newer run, then run CI with the required profile |
| `CI_RESULT_AMBIGUOUS` | More than one identity job ran, the run does not name exactly one pull request, or the forge lists a run without its jobs | With a retry hint, read again. Otherwise look at the run |

## Start a review before the full CI

A repository can run a smaller CI for each push, and the full CI only when a pull request
is next to merge. The record of the smaller run is then `UNAVAILABLE` with
`CI_PROFILE_INSUFFICIENT`. `ci_evidence_answer` says whether such a record is enough to
start a review. It never permits a merge: the merge needs `PASS` for the exact head and
base.

It returns a state and a reason. Start a review only on `accepted`. `unknown` does not
refuse the commit: a fact is missing, so get the fact and ask again. A `rejected` answer
has one of these reasons or the reason code of the record.

`evaluate_evidence` judges a run against the base that you pass. For a successful run of the
trusted workflow for this pull request and head, but another base, the record is
`CI_BASE_STALE`, whatever profile ran. Then prove that the base of the run is between the
recorded base and the tip, and give a failed proof as `run_base_proof`: `refused`, or `unknown`
when it could not run. After a successful proof, evaluate the run again with the proven base,
and give that base as `accepted_run_base`.

| State | Reason | Meaning |
| --- | --- | --- |
| `accepted` | `GREEN` | The record is `PASS` and names its pull request |
| `accepted` | `NARROWED_RUN` | The smaller run succeeded for this pull request, its head and a base that you accept |
| `rejected` | `NARROWED_POLICY_OFF` | The smaller run succeeded, but the repository does not permit it as a start |
| `rejected` | `EVIDENCE_BINDING_MISMATCH` | The record of the smaller run is for another pull request, head or base |
| `rejected` | `RUN_BASE_OUTSIDE_RANGE` | The record is `CI_BASE_STALE`, and you proved that the base of the run is not between the recorded base and the tip |
| `rejected` | `PR_CI_NOT_GREEN` | The record has no reason code that this release knows. A `PASS` record without a pull request is one |
| `unknown` | `CI_EVIDENCE_UNAVAILABLE` | There is no record, or its code is `CI_API_UNAVAILABLE`, `CI_RESPONSE_INVALID` or `CI_RESULT_AMBIGUOUS` |
| `unknown` | `RECORDED_BASE_MISSING` | You gave no base commit of the pull request |
| `unknown` | `MAIN_TIP_MISSING` | The record is `CI_BASE_STALE`, and the proof for the base of the run could not run |
| `unknown` | `RANGE_UNCLASSIFIED` | You could not tell which profile the changed files need |
