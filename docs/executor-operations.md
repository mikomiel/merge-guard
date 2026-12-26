# Operations of the merge executor

`merge_guard/operations.py` defines how a merge executor reaches the gate that does the
work. It is a library. Only the [rehearsal](queue-rehearsal.md) uses an adapter, with recorded
answers. The other queue commands read a stored answer with its `read_answer`. The interface can
still change, and later releases can add members.

You write an adapter with the members of `GateOperations` and wrap it in
`CheckedOperations`. The wrapper checks the input, passes the arguments on in the same
order, and checks the answer. It does not check the authority to write: the adapter does.

## What each operation does

| Operation | It must | Result keys beside `ok` and `code` |
| --- | --- | --- |
| `candidates(repository)` | List the pull requests to consider | `pull_requests`, and the keys of [the queue order](queue-order.md#the-listing) |
| `inspect(repository, pull_request)` | Read one pull request. After a write the read must be fresh | `pr_state`, `head_sha`, `base_sha`, and the [CI evidence keys](queue-evidence.md#the-answer) |
| `consent_preserved(repository, pull_request, consented_head, expected_head, expected_base)` | Say whether the consent for `consented_head` still covers this head and base. It returns a `bool`, and only `True` counts | None |
| `merge(repository, pull_request, expected_head, expected_base)` | Merge only at this head and base, or refuse | None defined |
| `refresh(repository, pull_request, expected_head, expected_base)` | Update the branch only from this head and base, or refuse | On success, `head_sha` |
| `mark_candidate(repository, pull_request, candidate)` | Set or clear the candidate mark | None defined |
| `queue_status(repository, descriptions, published)` | Publish the descriptions, which map a pull request number to `(description, head)`. The head is `None` for a text that is bound to no head | On success, `published` |

In the answer of `queue_status`, `published` maps the pull request number as a string to a
`[head, description]` pair, or to `None` for a write that is not proven. An absent key
differs from `None`.

The repository key is a short name of the adapter, not `owner/name`. It has lower-case
letters and digits, with single dots or with hyphens between them. The wrapper checks the
key, each pull request number and each SHA argument. In `queue_status` it checks only the
key and the numbers in `descriptions`: the adapter checks the heads, the texts and
`published`.

An answer of a record operation is a mapping. `ok` is always present and is a `bool`. When
`ok` is `False`, `code` is a text that is not empty. The wrapper returns a copy with all
other keys unchanged. The complete list of keys, and the set of codes with a special
effect, are not defined yet. They come with the executor.

Several threads can call the operations.

## Errors

| Error | Meaning |
| --- | --- |
| `operations_incomplete`, `operations_input_unusable` | The adapter was not called |
| `operations_answer_unusable`, or any exception of the adapter | The outcome is unknown. Read again before a second write |
| `OperationRefused(code, claim_error=None)` | The adapter raises it in place of an answer. The operation has the outcome `code`, as the [result record](queue-rehearsal.md#result-records-and-stop-codes) shows it. `claim_error` names an invalid claim |

[reasons.md](reasons.md#merge-executor-operations) has the cause of each code.

## Example

```python
from merge_guard.operations import CheckedOperations


class ExampleGate:
    """A synthetic adapter that knows no pull request and writes nothing."""

    def candidates(self, repository):
        return {"ok": True, "pull_requests": []}

    def consent_preserved(self, repository, pull_request, consented_head,
                          expected_head, expected_base):
        return False

    def refuse(self, *arguments):
        return {"ok": False, "code": "example_refused"}

    inspect = merge = refresh = mark_candidate = queue_status = refuse


gate = CheckedOperations(ExampleGate())
assert gate.candidates("example") == {"ok": True, "pull_requests": []}
```
