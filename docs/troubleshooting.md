# Troubleshooting

[Reason codes](reasons.md) lists every refusal code with its next action. This page
explains the cases that need more.

## The pull request is `BLOCKED` and a required check never ran

**Symptom.** The roll-up carries the gate's `review` status and no run of the
consumer's required check — commonly `checks` — for the exact head. The branch
protection rule is `strict`, so the pull request cannot merge, and with
`enforce_admins` on there is no manual override.

The gate names the condition: `review` is `pending` with the description
`required_check_missing: <name>`, and a merge run refuses
`required_check_run_missing`. A required check that exists but is red or still
running keeps its own `checks` context and the `required_check_not_success`
refusal; only a missing run produces this state.

**Cause.** `pull_request` workflows fire on `opened`, `synchronize` and
`reopened`. A new head can still have no run of the required check, for example
after a merge of the base branch, while the gate's own workflow did run for it. A
new event fixes it.

**Recovery.** Close the pull request and reopen it, or push any commit to the
branch. Either makes GitHub dispatch a new event for the head, so both required
contexts run again; reopening leaves the branch's history untouched.

A consumer whose required checks **all** run under `workflow_dispatch` can
recover with a command instead:

`gh workflow run <ci-workflow>.yml --ref <pr-branch>`

A dispatch restores only the required checks that the dispatched workflow
produces. A required check that runs only on `pull_request`, for example a
`dependency-review` job, stays without a run, and the gate still refuses: recover
by reopening or pushing. A dispatch also works only for a same-repository branch;
close/reopen is the fork-safe fallback.

Re-running an older workflow run is **not** a recovery. A re-run acts on that
run's own SHA, so it produces no evidence for the new head.

## The gate says `pending` and the review looks approved

Read the status description. `approved_at_head` means a qualifying approval is at
this head. `approval_before_base_change` means that the pull request got another base
branch after the approval: it needs
[a new approval](trusted-relay.md#what-an-approval-proves).
`current_head_approval_required` means none is at this head, and two causes are
worth checking:

- **The approval is at an earlier commit.** It does not count: not after a base
  update, and not after a commit that leaves the patch identical. A new head needs
  a new approval. `carry_unchanged_diff = true` does not change that in this
  release.
- **The approving identity does not qualify.** Only the configured reviewer, or a
  user the API reports as write, maintain or admin, counts by default. With
  `require_app_approval` enabled, only the configured App can approve. A
  maintainer can still block the change.

Request a fresh review of the current head, from a qualifying reviewer, rather
than re-running the review workflow: re-reading the old approval cannot change
either fact.

With `require_reviewed_head` on, an approval at this head can also be set aside
for its body. The description then names a `reviewed_head_*` reason: see the
next section.

The description `required_check_missing: <name>` is not a review verdict at all:
the approval is at this head, but a required check has no run for it. Use the
recovery in the section above.

## The gate says `pending` with a `reviewed_head_*` reason

These reasons exist only when `[review] require_reviewed_head` is `true`. The
approval is at this head, but the gate does not count it. Each reason names one
approval, the newest that was set aside. A different approval of the same head
that attests it still turns the gate green. An approval of an earlier head never
gets one of these reasons: it keeps `current_head_approval_required`.

| Reason | Meaning | What to do |
| --- | --- | --- |
| `reviewed_head_missing` | No line of the approval's body starts with `Reviewed-Head` (in any case, after leading spaces and tabs) | Submit a new approval whose body ends with `Reviewed-Head: <the 40-character head SHA>` |
| `reviewed_head_malformed` | The body has such a line, but it breaks the grammar: it is not the last line, there is more than one, or it is not `Reviewed-Head: ` and then 40 lowercase hexadecimal characters, with no text before or after | Submit a new approval with one line at the end, in exactly that form. A short SHA or an upper-case one never counts |
| `reviewed_head_mismatch` | The line is valid and names another commit than the head | Review the head, then submit a new approval that names it. If the head moved while you reviewed, the new commit needs its own review |
| `reviewed_head_edited` | The review was edited after it was submitted, by anyone, the reviewer included. The gate does not read the body of an edited review | Do not repair the old review. Submit a new approval of the head with the line |

A new approval replaces the old one: only the latest decisive review of a person
counts. Do not try to repair a submitted review: the edit time stays set.

When a verified maintainer's approval counts, it needs the line too.
The merger also needs the configured reviewer's own approval with the line.
If only a maintainer's approval qualifies, the gate is green and the merge run refuses with
`configured_reviewer_required_for_automerge`.

## A run fails with `review_edit_state_unusable`

**Symptom.** The `review` run exits 1 with
`merge_guard_refused: review_edit_state_unusable`. With `--apply`, it also
publishes `review_snapshot_unavailable` for the head of the pull request that it
could not read, so that head keeps no old green. The other heads get their verdict.
In a `merge` run the code is the `reason` of that pull request in the JSON output.
[A pull request that cannot be read](cli.md#a-pull-request-that-cannot-be-read) says when
that run exits 1.

**Cause.** With `require_reviewed_head` on, the gate reads the body and the edit
time of each review from GitHub's GraphQL API. The run fails when that read does
not complete: the call failed or timed out, the response is too large or is not
the shape that was asked for, the list of reviews is incomplete, or the response
lacks a review that counts. The gate never reads a missing record as an unedited
review.

**Recovery.** Run the workflow again. If the failure repeats, check that the
workflow grants `pull-requests: read`, as the example workflows do, and check
the status of GitHub. Do not turn the switch off to get past it: that removes
the protection for every pull request.

## A run is refused at the policy

These refusals exit 2 before the run reads the forge. Each names the field that
you change:

| Code | Cause | What to do |
| --- | --- | --- |
| `policy_require_reviewed_head_invalid` | `require_reviewed_head` is not `true` or `false` (a string such as `"true"` is not a boolean) | Write a TOML boolean |
| `policy_reviewed_head_requires_carry_off` | The switch is on and `carry_unchanged_diff` is `true` | Set `carry_unchanged_diff = false`. An approval binds to the one head that its line names, and every base update needs a new review |
| `policy_reviewed_head_forge_unsupported` | The switch is on and the forge is `forgejo` | Turn the switch off for that policy. This release reads the edit state of a review on GitHub only |

## A pull request is approved, green, and still not merged

Check, in this order:

1. **The required checks, on this head.** Every name in `required_checks` needs a
   completed, successful run for the exact head, from the Actions app. A run on an
   earlier head does not count. When several jobs have that name, in one workflow
   or in several, each must pass:
   [Check runs with one name](cli.md#check-runs-with-one-name). If a newer green run
   does not replace an older red one after you raise the pin, check that the workflow
   that merges grants `actions: read`.
2. **The ordinary-path allowlist.** The automation merges only paths listed under
   `[paths].ordinary`. Anything else is refused by the merge decision itself, as
   `sensitive_paths`: a person reviews it and a person merges it. That is the
   rule, not a stuck queue, and no amount of approval changes it.
3. **The base branch.** Protection is `strict`, so a head whose base has moved is
   refused until the branch is updated; the automation re-reads the exact head
   before merging.
4. **The repository of the head branch.** The gate never merges a pull request whose
   head branch is outside the gated repository, such as one from a fork. It gives
   `pull_request_from_fork`: a person reviews it and a person merges it. An approval
   still turns the `review` status green.

## A workflow did not run after a merge

**Symptom.** The gate merged a pull request, but a workflow with `on: push` for the
base branch did not start: a deployment, a release or a check of the new commit.
Nothing fails and nothing reports it. After a merge by a person the workflow runs.

**Cause.** The merge workflow gives the gate the workflow token. GitHub
[starts no `push` run](https://docs.github.com/en/actions/concepts/security/github_token)
for an event that this token causes.

**What to do.** Give the workflow a `workflow_call` trigger, and call it from
`merge-guard-merge.yml` in a job with `needs: merge` and
`if: needs.merge.outputs.merged == 'true'`. The commented `release` job in
[`examples/merge.yml`](../examples/merge.yml) has this form. One merge run lands at most
one pull request, so the job runs once for each. If the workflow also keeps its
`push` trigger, it still runs after a merge by a person.

## The gate stopped

**Symptom.** Pull requests stay open. The `review` status is missing or old.

**Cause.** The gate has no process of its own. It runs in the review workflow and
the merge workflow. When their runs fail or stop, the gate stops. A failed run is
visible on the Actions page. A run that never starts leaves no trace.

**How to notice it.** Call [`doctor`](cli.md#the-setup-check) from a scheduler
outside the repository. This script needs a clone of merge-guard, a copy of your
policy file, `gh`, `jq` and a token in `GH_TOKEN`. It exits with a non-zero code
when you must look:

```sh
#!/bin/sh
set -eu
out=$(python3 merge-guard/scripts/merge_guard.py doctor --forge github --policy merge-guard.toml)
printf '%s\n' "$out" | jq -e '.result
  | ([.checks[] | select(.check == "workflows") | .state] == ["ok"])
    and ([.last_success_at[] | . != null and now - fromdateiso8601 < 86400] | all)'
```

Alert on these:

- The `workflows` check is not `ok`. This includes `not_checked`: then nothing is
  known about the workflows.
- A time in `last_success_at` is `null` or older than your limit. The limit in the
  script is one day. Choose one that fits your schedules. GitHub can start a
  scheduled run late. A workflow without a schedule has no new runs in a
  quiet repository.
- The call itself fails.

`doctor` exits 0 also when it finds problems, so do not use its exit code alone.
Read the JSON. The `workflows` check needs `Contents: read` and `Actions: read`.
With a token that has few permissions, other checks can stay `not_checked`. For
this reason the script reads only the `workflows` check.

Do not run this check only as a scheduled workflow of the same repository. It can
stop together with the gate, for example when Actions is turned off, or when
GitHub disables the scheduled workflows of a public repository
without activity.
