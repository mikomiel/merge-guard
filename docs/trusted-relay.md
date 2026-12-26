# The trusted relay

The shipped workflows separate pull request events from status writes.
GitHub blocked `pull_request_target` in this public repository before any job
started ([issue #87](https://github.com/mikomiel/merge-guard/issues/87)).
You can keep that restriction in place.

1. `review-relay.yml` runs on `pull_request` events for the base branch
   (`opened`, `reopened`, `synchronize`, `ready_for_review`, `converted_to_draft`,
   `closed`, `edited`) and on `pull_request_review` events (`submitted`, `edited`,
   `dismissed`). It uses `permissions: {}`, checks out no code and prints one fixed
   message. For an edited pull request its job runs only when the base branch changed.
   GitHub still completes the run of another edit, without a runner, and that
   completion wakes the publisher too.
2. Completion of the relay or CI wakes `merge-guard-review.yml` via
   `workflow_run`. The publisher checks out only the protected default branch.
   It reads live reviews, refs and checks from the forge. It does not use a
   payload, artifact or checkout from the triggering run. A schedule repeats
   the check if the relay is delayed, for example on a first-time fork.

A new head needs its own approval. Drafts remain pending.
After a reopen or a return to ready state, the gate reads the current reviews.
Dismissal withdraws approval. With `require_reviewed_head` enabled, editing an
approval makes it unusable. A missing required check leaves the review pending.
A failed check has its own status and blocks merge even if `review` is green.

A pull request that changes or cannot be read during a run leaves only its own
heads pending; the others get their verdict
([cli.md](cli.md#a-pull-request-that-cannot-be-read)).
A pull request that closes during collection can receive a pending status.
Once it disappears from the open list, its old commit can retain a historical
status. The merger checks live open state, refs, approval and checks again.

- **Only the protected workflows write.** The shipped reviewer and queue
  use `workflow_run` and `schedule`. They pass no `EVENT_HEAD`. The engine still
  accepts `pull_request_target` for older review callers. Explicit merges accept
  only `repository_dispatch`. Neither mode accepts `workflow_dispatch`.
  It also refuses `--apply` unless `GITHUB_REF` is `refs/heads/<policy
  base_branch>`, `GITHUB_REF_PROTECTED` is `true`, and `GITHUB_WORKFLOW_REF`
  names the policy's workflow file at that branch.
- **The oldest eligible pull request merges first**, and one run lands at most one.
  A merge that the forge refused does not hold the next one. A merge that may have
  landed does ([cli.md](cli.md#a-merge-call-that-fails)).
- **The refs are read once more directly before the merge.** The merge call names the
  head, but not the base branch. A head or base branch that changed before that read stops
  the merge of this pull request. A base branch that changes after it is reported after
  the merge. An explicit request also checks the tip of the base branch and the
  mergeability in that last read.
- **Queue mode runs when the gate publishes.** `merge-guard-merge.yml` is
  triggered by `workflow_run` on `merge-guard review`, and by nothing else
  except the hourly schedule, so one completed gate run yields one merge
  attempt. The review workflow is itself triggered by CI and by the review
  relay, so a finished CI run and a review that arrives after CI both still
  reach a merge. Listing CI as a second trigger evaluated every head twice: the
  first run always preceded the gate publication and could not see a later
  review (#23). A schedule alone leaves an approved pull request blocked until
  the next scheduled run, which GitHub can start many hours late. That is how
  advisory-radar#37 happened.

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

`base_branch` is the default branch of the repository. It can have another name than
`main`, for example `master`. After a rename of that branch, the older runs keep the old
name, and a request that needs one of them as proof is refused. Requests work again when the
history has a run under the new name at an earlier tip of the base branch.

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
base branch tip. Gaps, exhaustion, reruns and requests older than five minutes from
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
Grant `statuses: write` only to the gate workflows and to a job like `publish`
in [Fork scan](#fork-scan), which never reads pull request files. Native
`reviewDecision` is not an input: it is a derived value that GitHub recalculates
and that drops approvals on a new commit in ways the gate cannot verify from a
snapshot. The status records what the gate saw, for the head it saw it on.

## Fork scan

GitHub holds the CI of a first-time contributor until a maintainer approves the
run. `.github/workflows/fork-scan.yml` scans such a pull request before that, as
data, and writes the `fork scan` status on its head. Another repository
can [call it](reusable-workflows.md#fork-scan).

1. `find` lists the open pull requests from forks whose head has no result yet.
   One run takes the five oldest.
2. `scan` fetches each head as Git objects. It runs Gitleaks on the new commits, and
   dependency review. It has a read-only token and runs nothing of the pull request.
3. `codeql` writes the files of each head without a checkout and runs CodeQL on them, in
   one job for each of: workflow and action files, Python, JavaScript with TypeScript.
   It skips Python or JavaScript without a changed file.
4. `publish` reads the conclusions of these jobs and writes the status.

| Status | Meaning |
|---|---|
| `success` | No strong finding. Weaker ones and unread code are possible: open the run. This is not a review |
| `failure` | A strong finding, or a scanner that failed. Open the run |
| `error` | The job was cancelled or is missing |

A CodeQL result is strong when its level is `error` or its security severity is 7.0 or
more, and it touches a line that the pull request changes: with its place, or with a step
of the data flow that CodeQL shows. The run lists the weaker ones that touch such a line,
and counts the others. A change that makes old code unsafe without touching its data flow
is only in that count. A possible secret, and each finding that fails dependency review, is
strong.

The run also lists the changed Python and JavaScript files that CodeQL did not read
completely: for example with a syntax error, or JavaScript over 10 MB or in a directory
whose name starts with a dot. It does not list other unread code, such as notebooks,
`.pyi` files and other languages.

Before you change the `codeql-action` version, repeat the planted-module check: put a
module that writes a marker for each name in `sys.stdlib_module_names` in `candidate`,
run the CodeQL CLI on its parent, and expect no marker. With `candidate` as root, expect one.

The status is information for the maintainer, not a required check. Each head is
scanned once. To repeat a scan, start the workflow on `main` with the number of the
pull request. A status that is not green gives `additional_status_not_green` for
that commit. The gate refuses a pull request from a fork in any case, so nothing
else changes. A head that a pull request of this repository also has is skipped,
so that a scan cannot block that one.

## What an approval proves

An approval is for one head on one base branch. Another base branch gives the same
head another diff, so an approval counts only when it was submitted after the last
base change of the pull request. In the same second is not after. Otherwise the
reason is `approval_before_base_change`, and the pull request needs a new approval.

- The rule holds for an approval of the head and for an explicit request, in
  `review` and in `merge`. A change request still blocks.
- A change that the forge makes itself counts too: GitHub and Forgejo can move a pull
  request to another base when its base branch was merged.
- The gate reads the base changes only when an approval would count otherwise. When it
  cannot read them, it refuses that pull request alone.
- A new commit on the same base branch is not a base change.

Required CI checks are bound to the head commit, not to the base branch. A run from
before the base change still counts. CI that must see the new base has to run again on
a new commit, and that commit then needs its own approval.

The gate also applies a timestamp plausibility check to an approval of `head`. It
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
pull request falls back to `current_head_approval_required`.

GitHub returns `commit_id: null` for a review whose commit no longer exists. Such
an approval counts for no head. Such a change request still blocks until the same
person approves or the review is dismissed. Any other value that is not a commit
SHA is refused with `invalid_review_commit`.
