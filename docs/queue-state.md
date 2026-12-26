# Queue state of the merge executor

`merge_guard/queue_state.py` defines the state file of a merge queue, validates it, locks
it and writes it. It is a library with one command that shows the queue and can unpark a
pull request. No merge mode uses it yet, and the interface can still change.

[queue-order.md](queue-order.md) says in which order a queue takes pull requests, and
[queue-evidence.md](queue-evidence.md) what the CI evidence of one permits.
[queue-rehearsal.md](queue-rehearsal.md) shows what a queue would do with a state.

The file is a scheduling memory: which pull request has the next turn and why another one
is parked. The forge, CI and the reviews stay the authority. Nothing in the file permits
a merge.

## File rules

The file is JSON in UTF-8 and at most 256 KiB. It and its directory belong to the user
that reads them, with no access for group or others. The file is a regular file with one
link. A missing file is an empty queue. A missing directory is an error.

The reader names its repositories. A row for any other repository refuses the whole file.
An unknown field also refuses it. File checks, the lock and the write need a POSIX system.

A writer holds an exclusive lock on `automerge.lock` in the directory of the state file.
This name is fixed, so all executors of one directory use the same lock. The lock file is
a regular file with one link and mode `0600`, and it belongs to root or to the caller.
The writer replaces the state file atomically: it syncs a temporary `.automerge-*` file,
renames it over the old file and syncs the directory. The next lock holder removes a
temporary file that a stopped writer left. So the state file itself cannot have the name
`automerge.lock` or a name that starts with `.automerge-`.

## Types

A "number" is an integer above 0. A "count" is an integer of 0 or more. A "time" is a
finite number of 0 or more. A "SHA" is 40 lower-case hex digits. A "digest" is 64
lower-case hex digits. A "code" is an upper-case letter and then up to 63 upper-case
letters, digits or `_`. A "run" is a pair of a number or `null`; the second is `null`
when the first is. An object "by pull request" has the number as its key, as a string.

## Top

| Field | Type | Presence |
| --- | --- | --- |
| `version` | the integer 1 | required |
| `repositories` | object, repository name to repository row | required |
| `cursor` | count | required |
| `last_pass` | time | optional |

## Repository row

| Field | Type | Presence |
| --- | --- | --- |
| `active` | active or `null` | required |
| `parked` | by pull request: parked | required |
| `published` | by pull request: `[SHA, text]` | optional |
| `consented` | by pull request: `[SHA, reason]` | optional |
| `rejected` | by pull request: `[SHA, number, code]` | optional |
| `suspects` | by pull request: `[SHA, number, second number, count]` | optional |
| `held` | 1 to 128 letters, digits or `._:+-` | optional |
| `review_ahead`, `serial_due` | number | optional |
| `agent_streak`, `normal_streak` | count | optional |
| `ticket_streak` | any value | optional |
| `main_rerun_checked` | `[SHA, result]` | optional |
| `clear_candidates` | list of different numbers | optional |
| `author_review_reruns` | by pull request: list of different SHAs | optional |
| `batch` | batch or `null` | optional |
| `pending_splits` | up to 16 lists of 1 to 8 different numbers | optional |

In `consented`, the reason is `renovate_major` or `renovate_premerge`. In `suspects`, the
second number can be `null`. In `main_rerun_checked`, the result is `RERUN_NOT_RED` or
`RERUN_LIMIT_REACHED`.

## Active

| Field | Type | Presence |
| --- | --- | --- |
| `pr` | number | required |
| `head`, `base` | SHA | required |
| `run` | run | required |
| `wait_since` | time | required |
| `started` | boolean | optional |
| `scanned` | time | optional |
| `refreshed`, `refreshed_head` | SHA | optional |
| `progress` | `[code, time]` | optional |
| `ci_missing` | `[SHA, time]` | optional |
| `unmergeable` | `[SHA, SHA, time]` | optional |
| `retained` | `[code, number]` | optional |

## Parked

| Field | Type | Presence |
| --- | --- | --- |
| `reason` | a reason from the owner table | required |
| `head` | SHA | required |
| `run` | run | required |
| `review` | `[review, verdict]` | required |
| `base` | SHA | optional |
| `since` | time | optional |
| `claim_sha` | digest or `null` | optional |
| `code` | code | optional |

In `review`, the first item is a number or `null`. The verdict is `REQUEST_CHANGES`,
`human_changes_requested`, `none` or `null`.

## Batch and member

| Batch field | Type | Presence |
| --- | --- | --- |
| `pr` | number | required |
| `branch` | text that starts with `mq/main/staging-` | required |
| `base`, `head`, `tree` | SHA | required |
| `members` | 1 to 8 members, no `pr` or `head` twice | required |
| `run` | run | required |
| `wait_since` | time | required |
| `rerun_used` | boolean | required |
| `progress` | `[state, time]` | optional |

In the batch `progress`, the state is `CI_RUN_MISSING`, `CI_RUN_QUEUED` or
`CI_RUN_IN_PROGRESS`.

| Member field | Type | Presence |
| --- | --- | --- |
| `pr` | number | required |
| `head`, `base` | SHA | required |
| `claim` | digest | required |
| `review` | text of digits, or `none` | required |

## Owner of a park

The owner says who must act before the pull request can move. [Parks](queue-parks.md) says
why a queue parks and what ends a park.

| Owner | Reasons |
| --- | --- |
| `author` | `changes_requested`, `conflict`, `ci_failed`, `claim_unavailable`, `author_hold` |
| `queue` | `ci_stalled`, `evidence_unavailable`, `mergeability_unknown` |
| `operator` | `review_execution_failed`, `gate_blocked`, `stuck`, `ci_run_missing`, `pull_ref_stale`, `already_in_base`, `renovate_ci_failed`, `renovate_changes_requested`, `renovate_major`, `renovate_premerge`, `renovate_labels_unknown`, `renovate_consent_missing`, `hold_labels_unknown`, `batch_orphan_untrusted` |

## Error codes

| Code | Cause | Next action |
| --- | --- | --- |
| `AUTOMERGE_STATE_INVALID` | The file is too large, is not JSON, breaks the format or has a row for a repository that you did not name | Name every repository of the file. If it is damaged, keep a copy and repair or remove it |
| `AUTOMERGE_STATE_DIRECTORY_UNAVAILABLE` | The directory does not exist, or the lock cannot look at it | Check the path and the access |
| `AUTOMERGE_STATE_DIRECTORY_UNSAFE` | Not a directory, another owner, or access for group or others | Correct the owner and the mode, for example `0700` |
| `AUTOMERGE_STATE_FILE_UNSAFE` | A reserved name, not a regular file, another owner, more than one link, access for group or others, or the system refused the read. For the lock file, see the file rules | Correct the file, for example mode `0600` |
| `AUTOMERGE_LOCK_UNAVAILABLE` | The lock file cannot be opened, for example it is a symbolic link | Check the lock file and the access |
| `AUTOMERGE_PASS_BUSY` | Another process holds the lock | Try again later |
| `AUTOMERGE_STATE_FULL` | The new state is above 256 KiB. The old file stays | Remove records that you do not need |
| `AUTOMERGE_STATE_WRITE_FAILED` | The system refused a step of the write. The file can be the old or the new one | Check the disk and the access, then read the queue |

## The command

```sh
python3 -m merge_guard.queue_state --state PATH --repository NAME [--repository NAME ...]
python3 -m merge_guard.queue_state --state PATH --repository NAME [...] --from NAME --unpark N [N ...]
python3 -m merge_guard.queue_state --state PATH --repository NAME [...] --from NAME --unpark-all
```

It prints one JSON object. For each named repository it shows `active` (`pr`, `head`,
`waiting_since`), `parked` (`head`, `reason`, `owner`) and `batch` (`pr`, `members`).
`waiting_since` is the later of the wait start and the last change of the CI run state.
A park for which the consent is for another head has the reason `renovate_consent_stale`,
with `consented_head` and `hold_label`.

To unpark is to remove the parked record of a pull request. Name every repository of the
file with `--repository`, and the one row to change with `--from`. The output is
`{"from": NAME, "unparked": {number: removed record}}`. A number that is not parked is
not in it. The command writes the file only when it removed a record. Without an unpark
it writes nothing. An unpark creates the lock file if it is absent.

The exit code is 0 on success, also when nothing matched. It is 1 for
`AUTOMERGE_PASS_BUSY`, and 2 for every other refusal. On a refusal the output is
`{"error": CODE}` and standard error has `merge_guard_refused: CODE`. A wrong argument
also exits 2, with a usage message.
