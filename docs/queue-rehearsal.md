# Queue rehearsal

`merge_guard/queue_rehearsal.py` is a command that shows what a merge queue would do with
recorded data. Use it to test a queue before it may write. It calls no forge and writes
nothing. No merge mode uses the queue yet, and the interface can still change.

## The command

```sh
python3 -m merge_guard.queue_rehearsal --state PATH --repository NAME [...] --from NAME \
    --operator LOGIN --executor LOGIN --listing FILE --answers FILE \
    [--marks-candidates] [--now SECONDS]
```

Name every repository of the [state file](queue-state.md) with `--repository`, and the row
to rehearse with `--from`. That name is the repository key of
[the operations](executor-operations.md#what-each-operation-does). `--operator` is as for
the [queue order](queue-order.md), and `--executor` is the account that the queue merges
with. The listing is the answer of [`candidates`](queue-order.md#the-listing); `-` is
standard input. `--marks-candidates` says that CI runs in full only on a marked merge
candidate. `--now` is the time of the run; without it the clock gives it.

## The answers file

```json
{"ok": true,
 "inspect": {"7": {"ok": true, "pr_state": "merged", "merged_by": "example"}},
 "consent_preserved": {"7": true},
 "mark_candidate": {"7": {"ok": false, "code": "EXAMPLE_REFUSED"}}}
```

Each section is optional and has the pull request number, as a text, as its key.

- A read with no recorded answer is refused with `REHEARSAL_ANSWER_MISSING`.
- A write is noted in `operations`. It succeeds unless the file has its answer.
- `merge` and `refresh` are always refused with `REHEARSAL_WRITE_REFUSED`.

The answers pass the same [checks](executor-operations.md#errors) as those of an adapter.

## The output

One JSON object.

| Key | Meaning |
| --- | --- |
| `from` | the row |
| `stopped` | `true` after an integrity stop |
| `results` | the result records, in the order they came |
| `operations` | the writes, each with `operation` and its arguments. `pr` is there for a write to one pull request |
| `messages` | the log lines of the run, in order |
| `before`, `after` | the row before and after the run |

The exit code is 0, also when `stopped` is `true`. On a refusal it is 2, the output is
`{"error": CODE}` and standard error has `merge_guard_refused: CODE`. The codes are those
of the [queue state](queue-state.md#error-codes), `queue_listing_unusable` and
`queue_answers_unusable` ([reasons.md](reasons.md#merge-executor-operations)). The new
state must pass the same checks and size limit as a real write.

## The steps

1. **Prepare** the row from the listing, in this order:
   1. Warn when a held or consented Renovate pull request left the listing and was merged
      outside the queue. Its consent is removed.
   2. Drop the parks of pull requests that left the listing.
   3. Give a park without `since` the time of the run.
   4. Change `ci_failed` to `renovate_ci_failed` for a Renovate pull request.
   5. Remove an active record whose pull request left the listing.
   6. With `--marks-candidates`, clear the candidate marks that wait in `clear_candidates`.
      A failed clear waits for the next run. A closed or active pull request is only
      removed from the list. Without the option, the list is emptied with no write.

The prepare step adds no result record.

## Result records and stop codes

A result record is `{pr, outcome, reason, claim_error, authority_integrity_failed}`. The
last two are present only when they apply. A failed operation gives the `outcome`
`retained`. Its `reason` is the code of an
[`OperationRefused`](executor-operations.md#errors), else `CANDIDATE_ERROR:` and the type
of the error. Damaged queue state is not a record: it ends the run.

After a result record with a stop code the turn does no more work: `INTERNAL_ERROR`,
`PR_MERGE_POSTCONDITION_FAILED`, `PR_MERGE_POSTCONDITION_FETCH_FAILED`,
`REVIEW_SUPERVISOR_INVALID` and `REVIEW_SUPERVISOR_UNAVAILABLE`. The record and the
summary then have `authority_integrity_failed` `true`. A failed read of a departed pull
request and a failed clear of a mark add no record. They are only logged, whatever the code.

An adapter adds its own codes of this kind in `TurnRules.stop_codes`, and gives
`TurnRules.executor_login`. It raises `OperationRefused` with a code, and with
`claim_error` when the claim is the cause. The command uses the default stop codes.
