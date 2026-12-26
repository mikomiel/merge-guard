# Queue order of the merge executor

`merge_guard/queue_order.py` reads a listing of open pull requests and says in which order
a merge queue takes them. It is a library with one read-only command. No merge mode uses
it yet, and the interface can still change.

## The listing

The listing is the answer of the [`candidates` operation](executor-operations.md).

| Key | Meaning |
| --- | --- |
| `ok` | `true` for a successful listing |
| `pull_requests` | list of pull request numbers; an absent list is empty |
| `head_refs` | number to head branch |
| `labels` | number to list of label names, or `null` when they could not be read |
| `drafts` | list of the numbers that are drafts |
| `queue_label_events` | number to label name to the newest event, `{actor, added}` |

A number is a text in the keys of an object. A Renovate pull request has a branch that
starts with `renovate/` or the label `renovate`. A staging pull request has a branch that
starts with `mq/main/staging-`; one malformed entry in `head_refs` means that none is known.

## Priorities

A lower rank comes first.

| Rank | Priority | Comes from |
| --- | --- | --- |
| 0 | high | label `queue/high` that the operator added |
| 1 | ticket | another program raised the pull request; no label gives it |
| 2 | normal | label `queue/normal`, or no priority label |
| 3 | low | label `queue/low` |

With several priority labels the lowest priority counts. The label `queue/high` counts only
when its newest event is an add by the operator; the case of the login does not matter.
Otherwise the pull request is normal, and it is listed as unverified (no usable event) or
untrusted (another account). A pull request that has `queue/normal` or `queue/low` too is
in neither list, because `queue/high` does not count there.

## Holds

| Reason | Cause |
| --- | --- |
| `author_hold` | label `gate/hold` |
| `hold_labels_unknown` | the labels could not be read |
| `renovate_major`, `renovate_premerge` | a Renovate pull request with label `major` or `premerge` |
| `renovate_labels_unknown` | the labels of a Renovate pull request could not be read |

A listing without the key `labels` has no label data and holds nothing.

## Slots

A slot gives a waiting group a turn. The counts are in the [queue state](queue-state.md).

- After 3 selections that are not Renovate (`agent_streak`), Renovate comes first inside
  each priority. Before that it comes after the others of its priority.
- After 5 normal selections (`normal_streak`), low comes before normal.
- After 3 ticket selections in a row (`ticket_streak`), ticket comes after normal.

## Pressure

The queue is deep with more than 15 flowing pull requests: not Renovate, staging, draft,
held or parked. A deep queue withholds the low pull requests. It does not withhold them
while the low slot is due, nor the one that `serial_due` names.

## The command

```sh
python3 -m merge_guard.queue_order --state PATH --repository NAME [...] --from NAME \
    --operator LOGIN --listing FILE
```

`FILE` is the listing as JSON, at most 4 MiB; `-` is standard input. Name every repository
of the state file with `--repository`, and the one of the listing with `--from`.

The output has `from`, `deep`, `order`, `priority_unverified` and `priority_untrusted`.
Each item of `order` has `pr`, `priority` (the rank), `effective` (the place of that rank
after the slots), `renovate`, `draft`, `hold`, `parked` (both a reason or `null`) and
`withheld`. The command selects nothing: a held, draft, parked or withheld pull request is
still in the list, with its mark. It reads the state without a lock and writes nothing.

The exit code is 0. On a refusal it is 2, the output is `{"error": CODE}` and standard
error has `merge_guard_refused: CODE`. The codes are those of the
[queue state](queue-state.md#error-codes) and `queue_listing_unusable`
([reasons.md](reasons.md#merge-executor-operations)). A wrong argument also gives 2, with a
usage message and no JSON.
