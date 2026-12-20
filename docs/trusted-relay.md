# The trusted relay

A review event cannot run code that is allowed to write to a repository. GitHub
runs `pull_request_review` workflows with the permissions of the pull request's
head, so granting them `statuses: write` or `contents: write` would let a fork
publish a green gate or merge itself.

merge-guard therefore uses two hops:

1. **`review-relay.yml`** — a no-op workflow triggered by
   `pull_request_review` (`submitted`, `dismissed`). It runs with
   `permissions: {}` and does nothing except complete.
2. **`merge-guard-review.yml`** and **`merge-guard-merge.yml`** — triggered by
   `workflow_run` on the relay (and on the review workflow respectively). A
   `workflow_run` workflow executes the copy of the file that lives on the
   repository's default branch, with the repository token, even when the
   triggering event came from a pull request. That is the reason its writes are
   trustworthy in practice.

The two rules that follow from this:

- **Nothing that runs on a pull request head may write.** The engine accepts
  `workflow_run`, `schedule` and `pull_request_target` for `review`, and
  `workflow_run` and `schedule` for queue merges. Explicit merges accept only
  `repository_dispatch`. Neither accepts `workflow_dispatch`.
  It also refuses `--apply` unless `GITHUB_REF` is `refs/heads/<policy
  base_branch>`, `GITHUB_REF_PROTECTED` is `true`, and `GITHUB_WORKFLOW_REF`
  names the policy's workflow file at that branch.
- **Queue mode runs when the gate publishes.** `merge-guard-merge.yml` is
  triggered by `workflow_run` on `merge-guard review`, and by nothing else
  except the hourly schedule, so one completed gate run yields one merge
  attempt. The review workflow is itself triggered by CI and by the review
  relay, so a finished CI run and a review that arrives after CI both still
  reach a merge. Listing CI as a second trigger evaluated every head twice: the
  first run always preceded the gate publication and could not see a later
  review (#23). A schedule alone leaves an approved pull request blocked for up
  to an hour, which is how advisory-radar#37 happened.

## Explicit requests

Use [request.yml](../examples/request.yml) **instead of** the queue workflow.
A maintainer must retire the old merger, stop pending runs and install this
one at a new path, `.github/workflows/merge-request.yml`. Keep the review and
relay workflows. Pin all gate actions to a commit supporting the new field;
older versions reject it. Check out only the protected default branch commit,
never pull request code. Set these fields in the existing policy:

```toml
[repository]
forge = "github"
base_branch = "main"

[review]
merge_workflow = "merge-request.yml"
request_sender_id = 71  # replace with the dedicated bot's numeric user ID
carry_unchanged_diff = false
require_reviewed_head = true

[paths]
dependency_update_exemption = false
```

Keep strict branch protection, including administrators, no bypass, force push
or deletion. Match all required check names to the policy and bind them to
Actions. Allow only ordinary paths. Exclude workflows, safeguards and their
tests, scripts, permissions, credentials, deployment and release files. A
maintainer owns this list. The final API write binds the head, not the base:
the gate rechecks both and relies on strict protection for an advancing base.

Use a dedicated App installation token to send a [repository dispatch](https://docs.github.com/en/rest/repos/repos#create-a-repository-dispatch-event)
with event type `merge-request-v1`. Its `client_payload` contains exactly
`repository` (owner/name), `pull_request` (positive integer), `expected_base`
and `expected_head` (full lowercase commit IDs). The event sender, Actions
actor ID and run actor must identify the configured bot, not a person, the
reviewer or the shared Actions bot. This authenticates a credential, **not a
program**. Isolate issuance and use to the requesting service. The dispatch
permission includes contents write: never hand the credential to clients.

Keep the run name, serialization and workflow history intact. The run name
identifies the pull request and head; GitHub records the base as the run SHA.
Only the first run for that tuple may act, even if it failed. The gate reads
up to 100 runs, requiring consecutive run numbers back to run one or a prior
main tip. Gaps, exhaustion, reruns and requests older than five minutes from
run creation fail closed. Even a refused dispatch can consume the tuple.
Do not rename or recreate the workflow to clear history. Verify real App and
run metadata before relying on this mode. If evidence is unavailable, leave
that merge to a person.

A dispatch response is not a merge result. After a lost reply inspect the run
and pull request; never replay the write. To roll back, disable intake and the
workflow, cancel pending runs and reconcile outstanding results. Do not remove
just the sender field: that would select queue mode again.

## The status, not the review decision

The gate publishes the `review` commit status for the exact head SHA. That
status must be written by `github-actions[bot]`: the `token` input cannot change
which identity a workflow using the repository token gets, and the engine
refuses a gate status published by any other creator.

Identity is not the only control, and this document should not pretend it is: a
same-repository workflow on any branch with `statuses: write` can also post as
`github-actions[bot]`. What makes the green meaningful is that the engine
re-derives the verdict from reviews and checks before merging, and that
`trusted_context` pins the workflow file reference at the policy base branch.
Grant `statuses: write` only to the gate workflows. Native
`reviewDecision` is not an input: it is a derived value that GitHub recalculates
and that drops approvals on a new commit in ways the gate cannot verify from a
snapshot. The status records what the gate saw, for the head it saw it on.

## What an approval proves

The gate applies a timestamp plausibility check to an approval of `head`. It
compares the review's `submitted_at` — the forge's own timestamp — with the head
commit's committer date, and refuses `approved_at_head` when the head committed
more than 300 seconds after the review was submitted.

This is a narrowing, not a proof, and the difference matters. It rejects the
association observed in practice, where the forge reassigned a review to a head
created 34 minutes after it was submitted (#15). It cannot establish what the
reviewer read: a committer date is chosen by whoever creates the commit, so a
head authored with a backdated date defeats the comparison. Closing that gap
needs an assurance the forge does not own, and this gate requires one only
when a policy turns on `require_reviewed_head`, which is off by default.
[design/reviewed-head.md](design/reviewed-head.md) compares the options and
records the decision (issue #20): the approving review ends with a
`Reviewed-Head:` line that names the head it read, and the gate refuses an
approval whose body was ever edited.

With the switch on, the evidence is the reviewer's statement, not the forge's
association. That proves that the holder of the reviewer credential named this
commit in a review that nobody edited. It does not prove that anyone read the
change with care, and it is as strong as the reviewer credential, the SHA that
the reviewer service writes, and the forge's record of edits. This release reads
that record on GitHub only: a Forgejo policy with the switch on is refused.
[cli.md](cli.md#the-reviewed-head) owns the rule.

`commit_id` alone is not trusted. The forge can reassign it to a commit that did
not exist at submission time, and `original_commit_id` is `null` in observed
data, so there is no immutable field to fall back to. A review whose
`submitted_at` is missing or unreadable, or a head without a usable committer
date, is a refusal rather than a pass. When an approval is skipped this way, the
pull request falls back to `current_head_approval_required` unless the
unchanged-diff carry applies.
