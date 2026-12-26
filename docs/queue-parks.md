# Parks of the merge executor

`merge_guard/queue_parks.py` says why a merge queue parks a pull request and what ends the
park. It is a library with one read-only command. No merge mode uses it yet, and the
interface can still change. Nothing here permits a merge.

A park record is in the [queue state](queue-state.md#parked), which also names the
[owner of each reason](queue-state.md#owner-of-a-park). The answer of `inspect` and the
words "failed run" and "review ready" are on the [CI evidence page](queue-evidence.md).

## More keys of the answer

The parks also read these keys. Each one can be absent.

| Key | Type | Meaning |
| --- | --- | --- |
| `ok` | boolean | `inspect` succeeded |
| `ci_run_id`, `ci_run_attempt` | integer or `null` | the CI run of the head, and its attempt |
| `latest_delegated_review_id` | integer or `null` | the latest delegated review |
| `claim_sha` | digest or `null` | the claim of the pull request, as 64 lower-case hex digits |
| `claim_error` | text or `null` | why the claim is not valid |
| `pr_state` | text | the state of the pull request. `draft`, `closed` and `merged` stop an early release, except of `claim_unavailable` |
| `agent_comments_pending` | boolean | new agent comments wait for a review |
| `agent_comment_review_base` | SHA or `null` | the base for that review |

## Result of a pass to park reason

Only a result with the `outcome` `retained` parks. The first row that fits wins.

| `reason` of the result, or the evidence | Park reason |
| --- | --- |
| `PR_QUEUE_HOLD` | `author_hold` |
| `PR_RENOVATE_HOLD` | the `hold_reason` if it is a known Renovate hold, else `renovate_labels_unknown` |
| `PR_CLAIM_UNAVAILABLE` | `claim_unavailable` |
| `PR_REVIEW_CHANGES_REQUESTED`, `CHANGES_REQUIRED` | `changes_requested` |
| `PR_NOT_MERGEABLE`, `PR_REFRESH_CONFLICT` | `conflict` |
| `PR_ALREADY_IN_BASE` | `already_in_base` |
| any other, with a failed run | `ci_failed` |
| a review execution code | `review_execution_failed`; `REVIEW_INCOMPLETE` only with `recovery_action` `operator` |
| a `CI_` code, with `ci_state` `unavailable` or `no_run` | `evidence_unavailable`; not for `CI_BASE_STALE`, `CI_API_UNAVAILABLE` or `CI_HEAD_STALE` |

The review execution codes are in `REVIEW_EXECUTION_FAILURE_CODES`. Other parts of the queue
give the other park reasons.

`park_record` makes the record. Give it the `code` for `stuck` (the code that `stuck`
returned) and for a `conflict` whose result was `PR_NOT_MERGEABLE`. The end of a park uses it.

## End of a park

`parked_changed` compares the record with a new answer. Do not call it for a reason in
`HOLD_PARK_REASONS`: `author_hold`, `hold_labels_unknown` and the four Renovate holds. Only
the end of the hold ends these parks. New CI or a new review does not.

These words are used below:

- **Changed**: another head, claim, run or review than in the record. A read without a run
  ID, or without the attempt of the same run, is not another run.
- **Regressed**: the same head with an older run ID. It is not another run and not green.
- **Green**: the parked head, not regressed, with `ci_state` `green`, or with a successful
  run that reads `CI_BASE_STALE`, or with a successful run that a review accepts and that
  reads `CI_PROFILE_INSUFFICIENT`.
- **Stale success**: a successful run with `CI_BASE_STALE` or `PR_BASE_STALE`.

| Park reason | The park ends when |
| --- | --- |
| `renovate_ci_failed` | another head or run, or green |
| `stuck` | another head |
| `claim_unavailable` | the answer proves a valid claim, or changed |
| `ci_failed` | green, or changed |
| `changes_requested` | changed, or new agent comments ask for a review of the parked head |
| `evidence_unavailable` | changed, or another base, or not regressed with `ci_state` `green`, `pending` or `red`, review ready or a stale success |
| `ci_stalled` | changed, or not regressed with a green or failed verdict, review ready or a stale success |
| `mergeability_unknown` | changed, or `mergeable` is `true` |
| `ci_run_missing` | changed, or `blocking_reason` is no longer `CI_RUN_MISSING` |
| `pull_ref_stale` | changed, or another base, or `blocking_reason` is no longer `CI_RUN_MISSING` |
| `conflict` | changed; with the code `PR_NOT_MERGEABLE` also when `mergeable` is `true` |
| all other reasons, without the holds | changed |

An answer always gives a verdict for the review, never `null`. So where `changed` counts, a
record with the review `[null, null]` always reads as changed.

A claim is valid when `ok` is `true`, `claim_error` is present and `null`, and `claim_sha`
is a digest.

## Early release

`releases_early` says that the cause of a park is gone, so the queue can end the park before
the turn and look at the pull request for an early review. It does not say that the review
can start. The caller still checks the state, the holds, the consent and "review ready".

It applies only to the reasons of the owners `author` and `queue`, without the holds.
`claim_unavailable` ends with a valid claim, also when something else stands in the way: the
park of a claim says nothing about the rest.

Each other reason needs an answer that is review ready and not regressed, with no draft,
closed or merged state, no hold, no requested change and no `mergeable` `false`. Its
`claim_error` is not `PR_CLAIM_MISSING`, `PR_CLAIM_MALFORMED`, `PR_CLAIM_OUTDATED_HEAD` or
`PR_CLAIM_OVERSIZED`. Another text does not stop the release. Then:

| Park reason | It also needs |
| --- | --- |
| `ci_failed`, `ci_stalled`, `evidence_unavailable` | nothing more |
| `changes_requested` | another head or review |
| `mergeability_unknown` | `mergeable` is `true` |
| `conflict` | `mergeable` is `true`, and the code `PR_NOT_MERGEABLE` or another head |

## The stuck counter

`stuck` counts in `active.retained` the passes in a row that kept the active pull request
with the same code. At 10 (`STUCK_PASS_LIMIT`) it returns the code, and the queue can park
the pull request as `stuck`. Another code starts at 1.

These results remove the count: a CI wait, an outcome that is not `retained`, a reason that
is not a code, a code that starts with `REVIEW_` or `PR_REVIEW_`, and these codes:
`CI_RUN_IN_PROGRESS`, `CI_RUN_QUEUED`, `CI_RUN_MISSING`, `CI_PROFILE_PENDING`,
`CI_BASE_STALE`, `PR_BASE_STALE`, `PR_CI_NOT_GREEN`, `PR_MERGEABILITY_UNKNOWN`,
`PASS_DEADLINE` and `GATE_LOCK_BUSY`.

## The command

```sh
python3 -m merge_guard.queue_parks --state PATH --repository NAME [...] --from NAME \
    --pr N --inspected FILE
```

Name every repository of the state file with `--repository`, and the row of the pull request
with `--from`. `FILE` is the answer of `inspect` for that pull request, as for the
[CI evidence command](queue-evidence.md#the-command); `-` is standard input.

The output is `{"from", "pr", "parked", "owner", "changed", "releases_early"}`.
`parked` is the reason as the queue state shows it. When `N` is not parked, `parked` and
`owner` are `null` and both answers are `false`.

For a hold, `changed` does not say that the hold ended.

The command selects and writes nothing, and it reads the state without a lock. A real queue
also looks at holds and consent before it moves the pull request.

The exit code is 0. On a refusal it is 2, the output is `{"error": CODE}` and standard error
has `merge_guard_refused: CODE`. The codes are those of the
[queue state](queue-state.md#error-codes) and `queue_inspection_unusable`
([reasons.md](reasons.md#merge-executor-operations)).
