# merge-guard: the consumer contract

This document is the frozen contract between the action and the repositories
that consume it. `tests/test_contract.py` pins the parts that can be checked
mechanically: the action inputs, the policy field set, the modes, the exit
codes, and the field and the codes of [the reviewed head](#the-reviewed-head). A change to any of them is a breaking change and needs a new release,
not a patch. Before 1.0.0 a breaking change raises the minor version
(0.1.0 to 0.2.0); the major version is reserved for the first stable release.

## The action

`action.yml` takes three inputs, and publishes one output, `merged`, which is `true`
only when an applied `merge` run landed a pull request. It is derived from the
envelope below, so it adds no command-line flag:

| Input | Required | Default | Meaning |
| --- | --- | --- | --- |
| `mode` | yes | — | `review` publishes the gate status; `merge` lands one eligible pull request. `status`, `batch`, `explain` and `doctor` are CLI-only (see below) |
| `policy` | no | `.github/merge-guard.toml` | Path to the consumer policy file, relative to the repository root |
| `token` | no | the workflow token | Token used by `gh` |

The action runs `python3 "$GITHUB_ACTION_PATH/scripts/merge_guard.py" <mode>
--apply --forge github --policy <policy>`. `scripts/merge_guard.py` is an entry
point, not the engine; the engine is the `merge_guard` package. The action is
the GitHub surface, so it names the forge itself: a policy file without `forge`
works through the action, and a policy file that names `forgejo` is refused
with `policy_forge_conflict`. See [The forge](#the-forge).

## The command line

```
python3 scripts/merge_guard.py <mode> [--policy PATH] [--forge FORGE] [--apply] [--json] [--version]
python3 scripts/merge_guard.py explain --pr N [--text] [--policy PATH] [--forge FORGE]
python3 scripts/merge_guard.py doctor [--text] [--policy PATH] [--forge github]
```

- `status` — read-only, **CLI only**. It computes the review verdict and writes
  nothing. The action always passes `--apply`, so `mode: status` through the
  action is refused; use the command line for it. `--apply` with `status` is an
  unusable input: exit 2, refusal on stderr.
- `review` — with `--apply`, publishes the gate status for the current heads.
  Without `--apply` it is a dry run.
- `merge` — with `--apply`, merges at most one eligible pull request, the oldest
  (the lowest number) first. It never merges a pull request whose head branch is
  outside the gated repository, such as one from a fork
  (`pull_request_from_fork`). Without `--apply` it decides every open pull request:
  see [The dry run of a merge](#the-dry-run-of-a-merge).
  With `request_sender_id` both forms require a trusted dispatch and consider only
  its target.
- `batch` — read-only, **CLI only**. It shows which open pull requests could land
  together, and why each other one could not: see [The batch preview](#the-batch-preview).
  `--apply` with `batch` is an unusable input: exit 2, `batch_is_read_only`.
- `explain` — read-only, **CLI only**. It says whether the gate would merge one pull
  request, and names every blocker with its cause and the next action: see
  [Why a pull request does not merge](#why-a-pull-request-does-not-merge).
  `--apply` with `explain` is an unusable input: exit 2, `explain_is_read_only`.
- `doctor` — read-only, **CLI only**, GitHub only. It compares the settings of the
  repository with what the gate needs: see [The setup check](#the-setup-check).
  `--apply` with `doctor` is an unusable input: exit 2, `doctor_is_read_only`.
- A head whose review verdict is a success is still reported `pending` with
  `required_check_missing: <name>` when a required check has no run for that
  head; the merge then refuses `required_check_run_missing`. A run that exists
  but is red or still running stays the `checks` context's signal.
- `--json` is accepted explicitly for scripted callers. It changes nothing:
  JSON is the only stdout format, except for `--text` with `explain` or `doctor`.
- `--forge github` or `--forge forgejo` names the forge when the policy file
  does not. A run that names no forge is refused with `policy_forge_missing`,
  exit 2. See [The forge](#the-forge).

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | The run completed. **It does not mean the verdict was positive.** The verdict is carried by the JSON `result` and by the forge status; a gate must never be built on the step's exit code alone |
| 1 | An operation failed after the inputs were accepted (forge API error, [an unreadable pull request](#a-pull-request-that-cannot-be-read), unproven postcondition, a review edit state that cannot be read: `review_edit_state_unusable`) |
| 2 | The inputs are unusable (unreadable or invalid policy, no forge named, the reviewed-head rule on Forgejo: `policy_reviewed_head_forge_unsupported`, no usable Forgejo URL or token, or a write to Forgejo), or a write was attempted outside a trusted workflow context |

## Output

stdout is one JSON object, for a completed run and for a refusal:

```json
{"mode": "<mode>", "apply": false, "result": {"heads": {"<sha>": ["pending", "<reason>"]}}}
```

**The exit code says whether the run completed. An object on stdout does not.** A refusal
exits 1 or 2, prints its line on stderr, and prints the object with `error` and its texts:

```json
{"mode": "<mode>", "apply": false, "result": null, "error": "github_api_failed", "cause": "<text>", "next_action": "<text>", "error_class": "http_error", "http_status": 403}
```

- `error` holds the text of the refusal line without `merge_guard_refused: `, and a failed
  request adds its [detail](#detail-of-a-failed-request).
- `cause` and `next_action` are the texts of [the reason table](reasons.md) for that code.
  Both are `null` when the table has no row for it or cannot be read.
- `policy` is the path of the policy file, only when that file cannot be read, is not
  UTF-8 or is not TOML.
- `result` is `null` when the run made no result. An `explain` run that fails on a read of
  its pull request, and a `merge` run that fails after it made its decisions, keep every
  blocker or decision in `result`. An explicit request keeps its decision only when the
  merge call failed.
- A read that fails in `doctor` is part of its result, so that run exits 0.

The exceptions: `--version`, `--help`, `explain --text` and `doctor --text` print text. A
refusal with `--text` prints nothing on stdout, unless `explain` already found blockers.
Wrong command-line arguments print the usage on stderr and no object, exit 2.

- `status` and `review` return `result.heads`: a map from head SHA to a
  `[state, reason]` pair.
- `merge` returns a list of `{number, head, eligible, merged, reason?, merge_error?, merge_unproven?, error_class?, http_status?, mergeability?, issues_closed?, issues_unclosed?, issues_unread?}`.
  [The squash commit](#the-squash-commit) and [The merge commit](#the-merge-commit) say
  what the merge writes.
  Explicit requests never issue separate writes to close issues. In queue mode,
  after a proven merge the engine asks the forge which issues the pull request
  closes (`closingIssuesReferences`, the forge's own parse of the body) and closes
  the ones still open. The engine never models Markdown. GitHub skips its own
  auto-close when the identity that merges lacks `issues: write`, which is why the
  merge workflow grants it and the engine repeats the close. `issues_unclosed`
  names what a refusal left open, `issues_unread` records that the forge's list
  could not be read at all (so nothing was evaluated), and the merge is never
  retried for either.
- `batch` returns one object: see [The batch preview](#the-batch-preview).
- `explain` returns one object: see [Why a pull request does not merge](#why-a-pull-request-does-not-merge).
- `doctor` returns one object: see [The setup check](#the-setup-check).
- `apply` is the flag of the command line. A completed `status`, `batch`, `explain` or
  `doctor` run always reports `false`. Their refusal of `--apply` reports `true`.

Refusals go to stderr. The first line is `merge_guard_refused: <code>` for an
unusable input or a failed operation, and `write_refused_outside_trusted_workflow`
for a write attempted outside the trusted context. A write to Forgejo is the
unusable input `merge_guard_refused: forgejo_write_unsupported`: no context
makes it, so it is not the trusted-context refusal.

A failed request adds [a second line](#detail-of-a-failed-request), and so does a policy
file that cannot be read, is not UTF-8 or is not TOML: `merge_guard_detail: policy=<path>`.
The last line is `merge_guard_next: <next action>`, when the reason table has one.

[Reason codes](reasons.md) lists every refusal code with its cause and the next
action.

### The job summary

The action also writes the result as a table to the summary of the job, for a person.
Only the action does this, not the command line.

- `merge` gives one row for each pull request in `result`: the number, `merged`,
  `not merged` or `not known` (`merge_unproven`), the reason code and the next action
  of [the reason table](reasons.md). After a merge, the next action names the linked
  issues that the run did not close, or says that it could not read them.
- `review` gives one row for each head commit, because its `result` has no pull request
  numbers: the state of the status, the reason code and the next action.
- A run that failed also shows its `error` code. An error that is not a code, and output
  that is not JSON, only point to the log.
- The table never holds a title, a login, a branch name or the name of a check.

Do not read the summary with a program: its form can change. When it cannot be written,
the result, the `merged` output and the exit code stay the same.

## A pull request that cannot be read

A failure that belongs to one pull request does not stop the others:

- `review --apply` publishes the verdict of every other head, then exits 1 with
  the error of the pull request that it could not read. Without `--apply`, and
  for `status`, the run exits 1 and prints no verdict.
- `merge` gives that pull request a decision with `eligible: false` and the error
  code as its `reason`, and decides the others. A run that merged one of them, or a
  dry run that found one eligible, exits 0, and its JSON also names each unreadable
  pull request. Otherwise the run exits 1 with the first error. An explicit request
  exits 1 when any read before the merge call fails.
- A head that several listed pull requests carry gets no success while one of them
  cannot be read, and `merge` still refuses it with `shared_head`. That includes
  a head that a pull request moved to during the run, when `merge` read that pull
  request again first. It does that only when the review verdict is a success.
- When the base branch cannot be read, the `merge` run stops and exits 1. The error code
  is the `reason` of the pull request that it was deciding. A dry run gives that code to
  each later pull request that the review lets through, and exits 1 also when an older
  one is eligible. An explicit request prints no decision then.
- When the list of pull requests cannot be read, or an entry has no usable head,
  `review --apply` sets every head it knows to `pending` and the run exits 1.

| Code | Where | Meaning |
| --- | --- | --- |
| `review_snapshot_unavailable` | `pending` reason | A pull request with this head, or the list of pull requests, could not be read. The run exits 1 |
| `review_snapshot_refs_changed` | `pending` reason | The head, the base, the draft state or the open state of a pull request with this head changed during the run. This is a normal race: it does not fail the run, and the next run decides the head |

## The dry run of a merge

`merge` without `--apply` lists every open pull request with its decision. It judges each
one alone, against the base branch as it is now, so several can have `eligible: true`.
`merge --apply` takes the first of them. That moves the base branch, so the next run
decides the others again.

With `--apply`, the run reads an eligible pull request once more, directly before the
merge call. When its head, its base branch, its open state or its draft state changed
after the decision, it gets `eligible: false` with the reason `refs_changed`, and the run
tries the next one. A dry run does not make this read. An explicit request has its own last
read: a change then ends the run with `request_target_changed`.

On GitHub, a pull request that waits for its first review costs about three requests, and
one whose review verdict is a success costs about twelve. Two of them read the
[base changes](trusted-relay.md#what-an-approval-proves). In a `review` run that is one
request, and only for an approval that would count. The number grows with
`require_reviewed_head`, with each person who reviewed, and with lists over 100 entries.

## The squash commit

`merge` squashes unless the policy asks for [a merge commit](#the-merge-commit). On
GitHub, it writes the text of the commit itself. Your repository settings for the default
squash message have no effect on it.

- The title is the title of the pull request on one line, and its number: `fix: a typo (#12)`.
- The message is the description of the pull request, with LF line ends, without blank
  lines at the start and without any white space at the end.
- A line that starts with `Co-authored-by:` is left out, in any letter case and also in
  a code block. Spaces before the name or before the colon do not keep it. All other
  text stays, for example `Closes #3`, a footer such as
  `BREAKING CHANGE:`, and an HTML comment. The messages of the commits on the branch
  are not used.
- For an empty description the gate sends an empty message. What GitHub writes then was
  not tested.
- A long description is sent whole. When GitHub refuses it, that is
  [a merge call that fails](#a-merge-call-that-fails). The output never holds the text.
- The text comes from the read that the decision used. A later edit has no effect.

[Explicit requests](trusted-relay.md#explicit-requests) get the same text. The proof
after a merge covers the head, the base branch and the merge commit, not the text.

## The merge commit

With `[repository] merge_method = "merge"`, `merge` makes a merge commit. The policy must
not set `carry_unchanged_diff = true`, and on GitHub it must set
`require_reviewed_head = true`.
The repository and each ruleset for the base branch must allow merge commits, which a
required linear history does not.

On GitHub, the gate writes the text:

- The title is `Merge pull request #12: <the title of the pull request on one line>`.
- The message is the same as [for a squash](#the-squash-commit).

On Forgejo, the gate sends no text: Forgejo writes its own title and no body.

The base branch gets more than the change:

- Every commit of the branch lands, with its message, author and email.
- `sensitive_paths` looks only at the net change. A file that the branch adds and later
  removes is in the history.
- GitHub marks another pull request as merged when its commits
  [become reachable](https://docs.github.com/en/pull-requests/reference/pull-request-merges#indirect-merges)
  from the base branch, also without an approval.
- A closing keyword in a commit of the branch can close an issue that the output does not
  name.

If you release with release-please, use `squash`.

## A merge call that fails

When the forge confirmed the merge and only the read after it failed, the merge
landed, and the run reports it. After any other error of the merge call the engine
reads the pull request again:

- It is merged at the expected head into the base branch: the merge landed, and the run
  reports it with `merged: true` and `merge_error`, and exits 0. This also holds for an
  explicit request.
- The forge refused the call (an HTTP 4xx status other than 408) and the pull request
  is not merged: the error code is the `reason`, and the run tries the next one.
- Anything else, such as a lost answer or a server error, proves nothing: the merge
  can still land and move the base, so the run stops. A merge into another branch than
  the base branch is reported in this way too, with `merged: false` and `merge_unproven`.
  Its `reason` is `merge_postcondition_unproven`, or the error of the call when the call
  itself failed.

A run in which no merge is known to have landed exits 1 with the first error.

| Field | Meaning |
| --- | --- |
| `merge_error` | The merge landed (`merged` is `true`), but the call, or the read that follows it, failed with this code |
| `merge_unproven` | `true` when the merge may have landed although `merged` is `false`. Look at the pull request before you act |

## Detail of a failed request

A code such as `github_api_failed` stays the same for every cause. These fields add
the cause to the decision of a pull request, and to a failed `merge` run next to
`error`. Every refusal of a failed request also prints them on stderr, in a second
line: `merge_guard_detail: error_class=http_error http_status=403`. They never hold
text from the forge.

| Field | Meaning |
| --- | --- |
| `error_class` | How the request behind `reason`, `merge_error` or `error` failed. `http_error`: the forge answered with an error status. `timeout`: no answer within the time limit of one request. `no_status`: the request failed and no HTTP status is known, for example without a network. `too_large`: the answer is over the size limit |
| `http_status` | The HTTP status, with `http_error` only |

When the forge does not answer, one run waits at most about two minutes for such reads.
After that it does not read the other pull requests, so that the job still has time
to write the `pending` statuses:

| Code | Where | Meaning |
| --- | --- | --- |
| `forge_read_time_exhausted` | `reason` of a decision; after `required_check_unknown:` in a `pending` reason | Not read, because earlier reads of this run used up the time to wait for an answer |

Known limit: when GitHub Actions runs of one name are in several check suites and one
of them is not a success, the engine also reads the workflow runs. A failure of that
read has no code and no detail: an older red run then still counts, and the reason is
`required_check_not_success` or `additional_check_not_green`. Its time does not count
towards the two minutes.

## A pull request that is not clean

With the reason `mergeability_not_clean`, the decision has one more field:

| `mergeability` | Meaning |
| --- | --- |
| `behind` | The head is behind its base branch |
| `conflict` | The merge has a conflict. Forgejo also reports this before it finished its check |
| `blocked` | A branch rule blocks the merge |
| `unstable` | A check or a status that is not required is not green |
| `not_computed` | The forge has not computed the mergeability yet: `mergeable` is `null`, or the state on GitHub is `unknown` |
| `other` | Any other state |

A forge computes the mergeability in the background. With `not_computed`, on GitHub and
on Forgejo, the run waits 5 seconds and reads that pull request once more. It does so
for at most three pull requests in one run.

## Why a pull request does not merge

`explain --pr 7` answers for one pull request, with the code that decides a `merge`:

```json
{"number": 7, "head": "<sha>", "eligible": false, "reason": "changes_requested",
 "blockers": [
   {"code": "changes_requested", "cause": "<text>", "next_action": "<text>"},
   {"code": "mergeability_not_clean", "mergeability": "behind", "cause": "<text>", "next_action": "<text>"}]}
```

| Field | Meaning |
| --- | --- |
| `reason` | What a `merge` run would report: the first blocker, or `eligible` or `eligible_dependency_update` |
| `blockers` | Every blocker that is visible now, each code once. The fields of [a failed request](#detail-of-a-failed-request) and `mergeability` are added as in a `merge` decision |
| `checks` | With `required_check_run_missing`, `required_check_not_success` and `additional_check_not_green`: the names of the checks that block, each name once |
| `state` of a check | With `required_check_not_success` and `additional_check_not_green`: `failed` when one of these runs ended in `failure`, `timed_out` or `startup_failure`. Else `unfinished` when one has not finished. Else `not_passed`: they ended without success. A blocker that would be `unfinished` has no `state` when a check of the head failed, because a job that waits for a failed job can stay unfinished |
| `cause`, `next_action` | The texts of [the reason table](reasons.md), their only source. Both are `null` when an installation has no copy of `docs/reasons.md`, which is not in the release manifest, or when the table cannot be read. Nothing else changes then |

`--text` prints the same answer as a short text for a person. In a name of a check, it
writes a character that is not printable as an escape, for example `\n`.

- One cause can give several codes. A branch behind its base can give `refs_changed`,
  `mergeability_not_clean` and `head_is_behind_base`.
- The review gives one blocker at a time: a change request hides a missing approval.
- When a read fails, the run exits 1 and prints the object with `error`. Blockers
  behind that read are then not visible. If the list of pull requests cannot be
  read, `result` is `null`, so the object names no blocker.
- `eligible` does not promise that the next run merges it: the oldest eligible pull
  request goes first. `request_sender_id` has no effect here, but a merge then needs
  a request.
- `explain` knows the other pull requests only from the list, so it does not see one that
  moved to the same head during the run. `merge` still refuses then.
- A number that is not an open pull request into the base branch gives `pull_not_ready`,
  with `head` as `null`. `explain` then reads that one pull request, and the blocker has
  the field `state`: `merged`, `closed`, `draft`, `other_base` or `not_found`, each with its
  own `cause` and `next_action`. For `merged` there is nothing to do. When that read fails,
  the run exits 1. A listed draft has the `state` `draft` too, and keeps its `head`. There
  is no `state` when a pull request that is not a draft came back into the list during
  the run.

## The setup check

`doctor` compares your policy file with the settings of the repository on GitHub, and
names each difference that stops the gate or weakens it, as far as the checks below read
it. In a clone of merge-guard, run
`python3 scripts/merge_guard.py doctor --forge github --policy <path to your policy>`:

```json
{"ok": false, "problems": 1, "not_checked": 1,
 "last_success_at": {"merge-guard-review.yml": "2026-01-31T12:00:00Z", "merge-guard-merge.yml": null},
 "checks": [
  {"check": "reviewer", "state": "ok"},
  {"check": "required_checks", "state": "problem", "code": "setup_check_not_required",
   "names": ["review"], "cause": "<text>", "next_action": "<text>"},
  {"check": "strict", "state": "not_checked", "code": "github_api_failed",
   "error_class": "http_error", "http_status": 404,
   "needs": "Contents: read, Administration: read", "cause": "<text>", "next_action": "<text>"}]}
```

**The run exits 0 with problems and with settings that it could not check. Never use
the exit code as a gate: read `problems` and `not_checked`.**

| Check | What must be true | Permissions of the token |
| --- | --- | --- |
| `reviewer` | `reviewer_id`, `reviewer_login` and `reviewer_type` are one account | none: the data is public |
| `repository` | `name` in `[repository]` is exactly the name on GitHub, with its letter case | `Metadata: read` |
| `squash_merge` | The repository allows squash merging, and so does each active ruleset for the base branch | `Contents: write`: GitHub shows the merge settings of the repository to no token with less |
| `merge_commit` | The repository allows merge commits, so does each active ruleset for the base branch, and neither a ruleset nor the classic protection requires a linear history | `Contents: write`, as for `squash_merge`, and `Administration: read` for a classic protection |
| `base_branch` | `base_branch` is the default branch, and it is protected | `Contents: read` |
| `required_checks` | The protection requires each of `required_checks` and `gate_context`, from GitHub Actions | `Contents: read` |
| `strict` | The protection requires an up-to-date branch | `Contents: read`, and `Administration: read` without a ruleset that requires it |
| `protection` | Administrators cannot bypass the required checks of the classic protection, and the base branch allows no force push and no deletion | `Contents: read`, and `Administration: read` for a classic protection without a ruleset that blocks both |
| `ruleset_bypass` | Nobody can bypass a ruleset that the gate depends on for the required checks, the up-to-date branch, or the block of force pushes and deletions | `Contents: read`, and `Administration: write` when such a ruleset exists: GitHub shows the bypass list only to a token that can change the ruleset |
| `workflows` | The files of `review_workflow` and `merge_workflow` are on the base branch, are enabled and have run, GitHub started the newest finished run of each event, and the newest 3 finished runs did not all fail | `Contents: read`, `Actions: read` |
| `pins` | Both files use the action at one full commit SHA | `Contents: read` |

- Only one of `squash_merge` and `merge_commit` runs: the one for the
  [`merge_method`](#policy-schema) of your policy.
- `ok` is true only when each check is `ok`. A check has one entry for each problem.
- `not_checked` means that a setting could not be read, so it says nothing about the
  setting. For `pins` it can also mean that a file does not use the action directly, for
  example with `uses: ./`; `needs` is then `null`. GitHub also answers 404 when the token
  lacks the permission in `needs`. A setting that the answer does not hold is
  `not_checked` too, with `setup_answer_unusable`.
- `names` holds the settings that the problem is about: the missing checks, the workflow
  file with its state or events, the base branch, the numbers of the rulesets, or the
  account, repository name, default branch or pins that GitHub has.
- Branch protection and active rulesets both count.
- `ruleset_bypass` looks at each requirement on its own. A bypass list is no problem when
  the classic protection or a ruleset without a bypass list enforces the same for everyone.
  An entry "For pull requests only" allows no push, so it does not count for the block of
  force pushes and deletions.
  The classic protection counts as enforced for everyone only when it includes
  administrators ("Do not allow bypassing the above settings").
  The bypass list of a ruleset of an organization or an enterprise needs a token that can
  change that ruleset.
- `workflows` reads the newest 100 runs of each file. No check reads the triggers or the
  `permissions` of a workflow.
- A run is finished when its `status` is `completed`. A run in progress hides no result.
- A workflow has the problem `setup_workflow_failing` when its newest 3 finished runs, over
  all events, ended with `failure` or `timed_out`. Runs that ended with `cancelled` or
  `skipped` do not count, as a failure or as a success. Any other result ends the row.
- `last_success_at` has one entry for each of the two workflow files. The value is the time
  when GitHub created the newest run that ended with `success`. It is `null` when no run
  that was read succeeded, or when the runs could not be read. The key is always present,
  also when `workflows` is not `ok`. It is in the JSON only, not in the `--text` output.
- `doctor` does not judge the age of a run. See [a stopped gate](troubleshooting.md#the-gate-stopped).
- A finished run whose time is missing, is not of the form `YYYY-MM-DDTHH:MM:SSZ` or is
  not a real time makes `workflows` `not_checked`, with `setup_answer_unusable`.
- `cause`, `next_action` and `--text` work as in `explain`.

## The batch preview

`batch` answers one question: if several pull requests could land in one step, which
ones would it be now? It lands nothing, and no other mode uses the answer.
[The design note](design/batch.md) has the rules and their reasons. The `result`:

```json
{"batch": [{"number": 4, "head": "<sha>"}, {"number": 6, "head": "<sha>"}],
 "left_out": [{"number": 5, "head": "<sha>", "reason": "batch_path_shared"}],
 "ready": 3, "reasons": {"batch_path_shared": 1}, "empty_by_order": false}
```

| Field | Meaning |
| --- | --- |
| `batch` | The members, oldest first: none, or two to eight |
| `left_out` | Every other open pull request with its `reason`. The fields of [a failed request](#detail-of-a-failed-request) and `mergeability` are added as in a `merge` decision |
| `ready` | How many pull requests the gate would let through, members included. One that only needs a base update counts, because a batch saves that update. So does one that only a person may approve |
| `reasons` | How many pull requests each reason keeps out |
| `empty_by_order` | `true` when the batch is empty only because the oldest pull request goes first: some of the younger ones could land together |

A pull request that is not ready keeps the reason that `merge` gives it, because the
same code decides both. When it is also behind its base, `batch` gives the reason that
would remain after a base update. These reasons keep a ready one out:

| Reason | Meaning |
| --- | --- |
| `batch_sensitive` | It changes a path that only a person may approve, so it lands alone |
| `batch_path_shared` | It changes a path that an older member also changes |
| `batch_full` | The batch already has eight members |
| `batch_alone` | No other pull request can join it, so an ordinary merge is enough |

- A member can still fail together with the others. Only CI on the combined tree shows that.
- When a pull request or the base branch cannot be read, the run exits 1 and prints the
  object with `error`. The numbers are then not complete.
- `request_sender_id` has no effect: `batch` always reads every open pull request.
- On Forgejo a pull request that is behind its base stays out with `head_is_behind_base`.

## Writes are trusted-context only

`--apply` publish and merge paths run only from the workflow file named in the
policy, on the default branch, with `GITHUB_REF`, `GITHUB_REF_PROTECTED`,
`GITHUB_REPOSITORY`, `GITHUB_EVENT_NAME` and `GITHUB_WORKFLOW_REF` agreeing.
When a write is refused with `write_refused_outside_trusted_workflow`,
`merge_guard_detail: check=<label>` (and `"check": "<label>"` in JSON output) names the
first check that failed (`not_github_actions`, `repository_mismatch`, `event_not_allowed`,
`ref_mismatch`, `ref_not_protected`, or `workflow_ref_mismatch`).
See `docs/trusted-relay.md` for how the workflow is reached and
`docs/troubleshooting.md` for the blocked-head recovery.

The trusted context is a GitHub Actions context. With a run whose forge is
`forgejo`, the command line refuses `review --apply` and `merge --apply` with
`merge_guard_refused: forgejo_write_unsupported`, exit 2, in every context: a
Forgejo write needs a trust argument of its own, and this release does not
define one. Running from another context does not change this refusal. Code
that builds the Forgejo adapter with `apply=True` itself owns that argument.

## Policy schema

`.github/merge-guard.toml` has exactly these fields. A field the schema does
not list is an unusable input, exit 2 (`policy_unknown_field: <path>`), not a
warning: a typo would otherwise silently change which rule runs.

| Section | Field | Meaning |
| --- | --- | --- |
| `[repository]` | `name` | `OWNER/REPO` this policy governs |
| | `base_branch` | Branch a merge lands on |
| | `forge` | The forge this policy governs: `github` or `forgejo`. There is no default: see [The forge](#the-forge) |
| | `merge_method` | `squash` by default, or `merge` for a merge commit. `merge` refuses `carry_unchanged_diff = true`, and on GitHub needs `require_reviewed_head = true`. See [The merge commit](#the-merge-commit) |
| `[review]` | `reviewer_id` | Numeric reviewer identity (a login can be renamed; an id cannot) |
| | `reviewer_login` | Reviewer login, checked together with the id |
| | `reviewer_type` | Reviewer actor type, `Bot` by default |
| | `require_app_approval` | Boolean, off by default. When enabled only the configured GitHub App bot may approve. Verified maintainers retain their veto. See [App approval](#app-approval). |
| | `required_checks` | Check contexts that must be green on the exact head |
| | `gate_context` | Status context this gate publishes, `review` by default |
| | `review_workflow` | Workflow file allowed to publish, `merge-guard-review.yml` by default |
| | `merge_workflow` | Workflow file allowed to merge, `merge-guard-merge.yml` by default |
| | `request_sender_id` | Omit for queue mode. A positive integer selects [explicit requests](trusted-relay.md#explicit-requests) instead: the numeric user ID of a dedicated GitHub App bot, not the App or installation ID |
| | `carry_unchanged_diff` | **Deprecated.** Boolean, `false` by default. The old rule behind it is removed, so `true` has no effect in this release: a new head needs a new approval. An older release reads an absent key as `true`, so keep an explicit `false`. A later release removes the key ([#48](https://github.com/mikomiel/merge-guard/issues/48)) |
| | `require_reviewed_head` | Off by default. When enabled each counted approval needs an unedited body ending in `Reviewed-Head: <head>`. Refuses `carry_unchanged_diff = true`. See [The reviewed head](#the-reviewed-head). |
| `[paths]` | `ordinary` | Allowlist of paths an authorised merge may touch; anything else is human-only |
| | `dependency_update_exemption` | Whether a dependency update is ordinary, off by default |

An `ordinary` entry has one of these forms:

- An exact path, for example `README.md`.
- A path with `*` in one or more segments, for example `docs/*.md`. `*` never
  crosses a `/`. No other character is a wildcard: `[`, `]` and `?` stand for
  themselves.
- `DIR/**` for `DIR` itself and everything under it, where `DIR` is an exact path
  without `*`.

`**` has a meaning only as that trailing `/**`. An entry with `**` in any other
place, for example `docs/**/guide.md` or `**`, is an unusable input, exit 2:
`policy_ordinary_paths_invalid: <entry> ...`. Earlier releases accepted such an
entry and read each `**` like `*`. To keep that meaning, write `*`. An entry with
`*` before the trailing `/**`, for example `docs/*/**`, is refused in the same way.
Earlier releases read that `*` as a plain character, so the entry matched no
ordinary path.

A renamed file is judged on its old path and on its new path. When the forge
returns a rename without its old path, `merge` reports that pull request as not
eligible, with the reason `invalid_changed_path`. So it does for a changed file
whose status is missing or is not one of `added`, `removed`, `deleted`,
`modified`, `changed`, `renamed`, `copied` and `unchanged`, because such a file
could be a rename that names no old path.

Changing the policy file is a human decision in a consumer repository: it is a
sensitive path, and so are the workflows that read it.

## Check runs with one name

This section is about GitHub. For Forgejo, see [Forgejo](#forgejo).

Several jobs can have the same name, in one workflow or in different ones. The
gate reads the runs of that name on the exact head as follows:

- **One workflow.** Its newest run counts. A re-run of all jobs or of the failed
  jobs, a new run after a reopen and a run by `workflow_dispatch` each replace the
  older run.
- **Several jobs in one workflow run**, for example a matrix job with a fixed
  `name`. Every one of them counts. A required name needs `success` from each: a
  skipped job is not enough, although another job of that name passed. Any other
  name must be `success`, `neutral` or `skipped` in each.
- **Different workflows.** Each workflow is separate evidence. A required name
  needs `success` from every workflow that has a run of it: a run that was
  skipped in one workflow is not enough, although another workflow passed. Any
  other name must be `success`, `neutral` or `skipped` in every workflow.
- **Unknown workflow.** No run of another check suite replaces such a run, so an
  older red run still refuses.
- **Another app**, for example code scanning. Its newest run of a name counts.

The refusals are `required_check_not_success` and `additional_check_not_green`.

The attempts of one workflow run share a check suite. The gate asks GitHub for the
latest check runs only (`filter=latest`), and that answer leaves out the runs of
an older attempt.

A check run does not name its workflow. When runs of one name from GitHub
Actions are in more than one check suite and one of them is not `success`, the
gate also reads the workflow runs of the head (`actions/runs?head_sha=`). That
read is why `examples/merge.yml` grants `actions: read`. Only the workflow that
merges needs the grant: a review only asks whether a required check has a run at
all, and the workflow does not change that answer. A public repository answers
this read even without a login. A private repository is expected to need the
grant; this was not tested. When the
read fails, the workflow is unknown and the gate fails closed for that head: a
newer green run does not replace an older red or cancelled one, so recovery by a
reopen or a dispatch does not work. A re-run of the failed jobs still does.

## App approval

Set `require_app_approval = true` in `[review]` to require the configured
reviewer's numeric user ID, login and `Bot` type for approval. Set
`forge = "github"` in `[repository]`. Choose the reviewing App's bot account.
The gate compares its identity on reviews. It cannot verify how the App
performed the review. Forgejo derives actor type from configuration.

A verified maintainer can still request changes. A later approval withdraws
that person's veto without satisfying the gate. The author cannot approve.
The approval must be of the head, and the timestamp and reviewed-head rules still
apply. Older pins reject the new field even when false. Update the pin before
adding it.

A non-boolean value gives `policy_require_app_approval_invalid`. A missing or
incompatible forge, a non-bot reviewer or the shared GitHub Actions account
gives `policy_app_approval_requires_github_bot`. Both errors exit 2.

## The reviewed head

`[review] require_reviewed_head` is a boolean and is `false` by default. While it
is off, the engine reads no review body and nothing in this section applies. The
reasons for each rule are in [design/reviewed-head.md](design/reviewed-head.md).

With the switch on, an approval counts for the head only when all of these hold:

- It is the latest decisive review of its submitter, its state is `APPROVED`, and
  its `commit_id` is the head. The submitter is the configured reviewer, or a
  user that the API verifies as write, maintain or admin, and is not the pull
  request author. With `require_app_approval` only the configured App can
  approve. Every counted approval needs the line.
- It passes the timestamp check: an approval that was submitted more than 300
  seconds before the head's committer date is ignored, as it is with the switch
  off, and it produces no `reviewed_head_*` code.
- It was submitted after the last change of the base branch of the pull request, as
  with the switch off ([what an approval proves](trusted-relay.md#what-an-approval-proves)).
- It was never edited. "Edited" means that the GraphQL field
  `PullRequestReview.lastEditedAt` of the review is not null. Every edit refuses,
  the reviewer's own included. The gate does not infer an edit from any other
  field.
- Its raw Markdown body ends with the line below, which names the head.

```text
Reviewed-Head: 0123456789abcdef0123456789abcdef01234567
```

The gate reads the body and `lastEditedAt` of a review from the same GraphQL
node, so no edit can fall between two reads, and it reads them again just before
`merge` merges. It stops at the first step that gives a result:

1. An edited review: `reviewed_head_edited`. The body is not parsed.
2. Split the body at LF. From each line, remove one trailing CR, then trailing
   spaces and tabs. Ignore the empty lines at the end.
3. A line is a *candidate* when, without its leading spaces and tabs, it starts
   with `reviewed-head`, in any case. No candidate: `reviewed_head_missing`.
4. More than one candidate, a candidate that is not the last line, or a last line
   that does not fully match `Reviewed-Head: [0-9a-f]{40}`:
   `reviewed_head_malformed`. The key has this exact case, one space follows the
   colon, and the value is 40 lowercase hexadecimal characters.
5. A value that is not the head: `reviewed_head_mismatch`. Otherwise the line
   attests the head.

The verdict is the first of these that applies:

1. A change request from a trusted identity: `failure`, `changes_requested`.
2. An approval that attests the head: `success`, `approved_at_head`.
3. The `reviewed_head_*` code of the newest approval of the head (the highest
   review id) that was set aside for its edit or its line, or
   `approval_before_base_change` when its line is good: `pending`.
4. `pending`, `current_head_approval_required`.

A `reviewed_head_*` code applies only to an approval whose `commit_id` is the head.
An approval of an earlier head keeps `current_head_approval_required`, whatever
its body says. A draft still reads `pull_request_is_draft`. A bad line is a
reason for that head, never a refusal of the run, so it cannot block the other
pull requests. `merge` still needs the configured reviewer's own approval, and
that approval needs the line too, so an approval of a verified maintainer that
attests does not merge a pull request by itself
(`configured_reviewer_required_for_automerge`).

The codes of this rule:

| Code | Where | Meaning |
| --- | --- | --- |
| `reviewed_head_missing` | `pending` reason | No line of the approval's body is a candidate |
| `reviewed_head_malformed` | `pending` reason | The line breaks the grammar or the position rule, or there is more than one candidate |
| `reviewed_head_mismatch` | `pending` reason | The line is valid and names another commit |
| `reviewed_head_edited` | `pending` reason | The review was edited after submission |
| `review_edit_state_unusable` | operation failure, exit 1 | The response that holds the bodies and the edit state is unreadable, is incomplete, or lacks a counted review. `review --apply` then publishes `review_snapshot_unavailable` for the head of that pull request. In a `merge` run the code is the `reason` of that pull request. [A pull request that cannot be read](#a-pull-request-that-cannot-be-read) says when that run exits 1 |
| `policy_require_reviewed_head_invalid` | unusable input, exit 2 | The switch is not a boolean |
| `policy_reviewed_head_requires_carry_off` | unusable input, exit 2 | The switch is on and `carry_unchanged_diff` is `true`. An approval binds to the one head that its line names, so the policy cannot also ask to keep it for another |
| `policy_reviewed_head_forge_unsupported` | unusable input, exit 2 | The switch is on and the forge is `forgejo`: this release reads a review's edit state on GitHub only |

`docs/troubleshooting.md` says what to do for each code.

`merge_guard.policy.require_forge` refuses Forgejo once the forge is known, and
the policy file may leave the forge to `--forge`. The command line therefore
refuses it before any request.

`require_reviewed_head` is a field of the frozen schema, so adding it is a release,
not a patch. A release that does not know the field refuses it with
`policy_unknown_field: review.require_reviewed_head`, and an engine from before
that check ignores it, so the protection would not run. Add the field to a policy
file in the same change as the pin of a release that knows it, and let the
reviewers write the line before you turn the switch on.

## The forge

A run reads exactly one forge, and there is no default forge. The policy file
names it as `forge` in `[repository]`, and the command line names it with
`--forge`. The action passes `--forge github`.

| `forge` in the policy | `--forge` | Result |
| --- | --- | --- |
| absent | absent | Refused: `policy_forge_missing`, exit 2 |
| absent | `github` or `forgejo` | The forge that `--forge` names |
| `github` or `forgejo` | absent | The forge that the policy names |
| `github` or `forgejo` | the same forge | That forge |
| `github` or `forgejo` | the other forge | Refused: `policy_forge_conflict`, exit 2 |

A `forge` value other than `github` or `forgejo` is refused with
`policy_forge_invalid`, exit 2. In the library, `merge_guard.policy.require_forge`
applies the same rule: it returns the policy with its forge named, or it
refuses with these codes. Each adapter refuses a policy that names the other
forge with `policy_forge_conflict`. The Forgejo adapter also refuses a policy
that names no forge with `policy_forge_missing`. The GitHub adapter still
accepts such a policy, as it did before the key existed, so library code
written against it keeps working; call `require_forge` first to refuse it.

**This is a breaking change for the command line.** A command-line run whose
policy file names no forge now exits 2 with `policy_forge_missing`. Add
`--forge github` to the command, or add `forge = "github"` to the policy file.
The action does not change: it names GitHub on its run line, so a policy file
without the key keeps working there.

Add the key to a policy file in the same change as the pin of a release that
knows it. A release without the key refuses it with
`policy_unknown_field: repository.forge`.

## Forgejo

The Forgejo adapter reads the Forgejo REST API (`/api/v1`) with the Python
standard library. The command line takes the instance and the token from the
environment:

| Variable | Meaning |
| --- | --- |
| `FORGEJO_URL` | The base URL of the instance, for example `https://forgejo.example`. It must use `https`, or `http` to `localhost`, `127.0.0.1` or `::1`. It must not contain a user name or a password, not even an empty one before an `@`, and it must not contain `?`, `#`, a space or a control character (Unicode category Cc: U+0000 to U+001F and U+007F to U+009F). The host and the port must not hold `%`, percent-encoded or not. A port, when it names one, is a number from 1 to 65535 |
| `FORGEJO_TOKEN` | An access token with the scopes `read:user`, `read:repository` and `read:issue`. A caller that writes through the library also needs `write:repository` and `write:issue` |

The account of the token needs admin permission on the repository. Forgejo
shows the permission of another account only to an administrator, and the gate
reads it for each person whose review is decisive. Without it, that read fails
with `forgejo_api_failed`, and the pull request is [a pull request that cannot be
read](#a-pull-request-that-cannot-be-read).

The adapter was checked against the source of Forgejo 17.0.1. On an instance
without the endpoints for Actions runs and jobs, the read of the CI evidence
fails with `forgejo_api_failed`.

The repository must have Forgejo Actions turned on, because the adapter reads
the CI evidence from the Actions runs and jobs. `read:repository` covers those
reads. When Actions is off for the repository, the read fails with
`forgejo_api_failed`: `review` and `status` report an approved head as
`required_check_unknown: forgejo_api_failed`, and `merge` refuses, exit 1.

A missing or unusable value is refused before the first request with
`forgejo_url_missing`, `forgejo_url_invalid` or `forgejo_token_missing`, exit 2.
A URL that does not parse, for example an IPv6 address without its closing
bracket, is `forgejo_url_invalid`, and so is a port outside 1 to 65535.
The adapter sends the token only in the `Authorization` header. It does not
follow a redirect, it reads at most 4 MiB of a response, and it refuses a body
that is not JSON. An `http` request never goes through a proxy, even when
`http_proxy` names one, because the token travels in clear text. An `https`
request uses the proxy that `https_proxy` names, and the token stays inside the
encrypted tunnel.

The verdict rules and the refusal codes are the same as on GitHub. A code that
names the forge starts with `forgejo_` where the GitHub code starts with
`github_`. Forgejo returns other records than GitHub, and the adapter maps them
as follows:

- **Checks.** Forgejo has no check runs. A check is a job of a Forgejo Actions
  run for the exact head. The adapter lists the runs for the head
  (`actions/runs?head_sha=`), refuses a run that names another commit with
  `forgejo_run_unusable`, and reads the jobs of each run. Forgejo Actions sets
  the state of a job, so an account cannot write the result of a check through
  the API.
- **The name of a required check** is the name of a job, as on GitHub: the
  `name` that Forgejo returns for the job (`actions/runs/<id>/jobs`). It is
  also the job part of the context of the status that Forgejo Actions writes
  for the job, `<workflow> / <job> (<event>)`: for the context
  `ci / test (pull_request)`, the name is `test`.
- **Job states.** `success` and `skipped` keep their meaning, and `failure` and
  `cancelled` are failures. `waiting`, `running`, `blocked` and `unknown` are a
  check that has not finished. Any other state is refused with
  `forgejo_job_unusable`.
- **Jobs with one name.** When jobs of more than one run for the head have the
  same name, they are one check. A re-run changes a job in place, so Forgejo
  shows no newer job to prefer. The check has not finished while one of the
  jobs has not. When all have finished, the check failed when one of the jobs
  failed or was cancelled. Otherwise it passed when one of the jobs passed, and
  it was skipped when all of the jobs were skipped.
- **Statuses.** A commit status is never a check, whoever wrote it. Forgejo
  Actions writes a status for each job of a push, a pull request or a release,
  with the context `<workflow> / <job> (<event>)` and no `creator`. Forgejo
  also shows no `creator` for a status whose account was deleted. The adapter
  leaves out a status with no creator only when its context ends as the status
  of a job of the head does (`/ <job> (<event>)`): that job is the evidence.
  Every other status is a status, as on GitHub, and it must be `success`.
- **The gate status.** The gate status (`gate_context`) counts only when the
  account of `FORGEJO_TOKEN` wrote it. A gate status from another account is
  refused with `untrusted_review_status`. Give the gate an account of its own:
  a person who can use that account can write a gate status that counts.
- **Reviews.** `APPROVED`, `REQUEST_CHANGES`, `COMMENT` and `PENDING` have the
  meaning of the GitHub states. A dismissed approval or change request is
  `DISMISSED`, as on GitHub. A review request is not a review. Any other state
  is refused with `unknown_review_state`. The configured reviewer is the
  account whose id and login both match `reviewer_id` and `reviewer_login`, and
  its actor type is `reviewer_type`. Every other account is a user.
- **The review list** must hold as many reviews as its count names. Forgejo
  counts the pending reviews of other accounts but returns them only to a site
  administrator, and no response tells such a review from a review that the
  list left out, for example a change request. A review list that does not
  hold its count is refused with `forgejo_review_list_incomplete`, and the pull
  request is [a pull request that cannot be
  read](#a-pull-request-that-cannot-be-read).
- **Base changes.** The adapter reads them from the timeline of the pull request
  (`issues/<number>/timeline`, type `change_target_branch`), which needs the scope
  `read:issue`. It first asks for the list without a page. Forgejo 17 then returns
  the whole list; this was checked on Forgejo 17.0.1. The source of Forgejo 18.0,
  which was not released when this was written, always returns pages
  ([#13960](https://codeberg.org/forgejo/forgejo/pulls/13960)) and counts the whole
  list ([#15352](https://codeberg.org/forgejo/forgejo/pulls/15352)). When the count
  is larger than the first answer, the adapter reads the list in pages, as
  described under **Lists**, and they must hold that count. It reads at most 10 pages, so
  a longer timeline is refused. An entry that is deleted while the pages are read can
  hide another one when a new entry replaces it in the count. This is tested with
  synthetic responses only, not on Forgejo 18.0. Forgejo gives the time when a review
  was started, so a review that was started before the base change does not count, even
  when it was submitted after it: approve again. When the list does not hold its count,
  is over 4 MiB or cannot be read, the pull request is [a pull request that cannot be
  read](#a-pull-request-that-cannot-be-read).
- **Maintainers.** The rules for a maintainer's review are the same. Forgejo
  reports a maintainer's permission as `write`, `admin` or `owner`. A Forgejo
  login can hold `_` and `.`. A login that starts with `.` or holds `..` is
  refused with `maintainer_identity_unusable`. On GitHub a login can hold `_`,
  as the login of an enterprise managed user does, but not `.`, and the
  permissions do not change.
- **Mergeability.** A pull request can merge only when Forgejo reports it as
  `mergeable`.
- **Merge.** The adapter merges with `head_commit_id` set to the head that the
  gate read, so Forgejo refuses the merge when the head moved. The adapter then
  reads the pull request again and refuses with `merge_postcondition_unproven`
  unless it is merged at that head into the base branch.
- **Changed files.** Forgejo computes the changed files of a pull request at
  `refs/pull/<number>/head`, and it moves that ref to the head branch in the
  background. Each file names the commit of its list (`contents_url` ends with
  `?ref=<commit>`). A list for another commit than the head is refused with
  `forgejo_files_head_mismatch`.
- **Lists.** Forgejo returns lists in pages. The adapter reads the page size
  from `/api/v1/settings/api`, and reads pages until it holds as many items as
  the count of the list names: `X-Total-Count`, or `total_count` for the
  Actions runs. A count that is missing or that changes between pages is a
  refusal, and so is an item that appears twice
  (`forgejo_page_item_repeated`). A list that does not hold as many items as
  its count names is refused with `forgejo_pagination_incomplete`, and the
  review list with `forgejo_review_list_incomplete`. The adapter reads the
  commit statuses in the order of their index (`sort=leastindex`), which
  Forgejo keeps unique for each commit, so that a status cannot move from one
  page to another.

Limits of this release:

- The command line does not write to Forgejo. `review --apply` and
  `merge --apply` are refused with `forgejo_write_unsupported`: see [Writes are
  trusted-context only](#writes-are-trusted-context-only). `status` works, and
  so do `review` and `merge` without `--apply`.
- The reviewed-head rule is not available. A policy with
  `require_reviewed_head = true` and the forge `forgejo` is refused with
  `policy_reviewed_head_forge_unsupported`, exit 2, because this release reads
  the edit state of a review on GitHub only: see [The reviewed
  head](#the-reviewed-head).
- While another account has a pending review on an open pull request, that pull
  request cannot be read (`forgejo_review_list_incomplete`), unless the account
  of `FORGEJO_TOKEN` is a site administrator: Forgejo counts that review but does
  not return it. Its head gets no success, each `review` run exits 1, and `merge`
  does not merge it ([A pull request that cannot be
  read](#a-pull-request-that-cannot-be-read)). Any account that can submit a
  review on the repository can cause this. The pull request can be read again
  when the author of the pending review submits or deletes it, when a site
  administrator deletes it, or when that pull request is closed.
- A result that only a commit status reports, for example a result of another
  CI system, is not a check. It blocks the merge while it is not `success`, as
  on GitHub, but it cannot be a required check.
- A status with no creator whose context ends as the status of a job of the
  head does is left out, also when a deleted account wrote it. The job decides
  that check.
- Jobs of two runs for one head that have one name are one check. On GitHub the
  newest run of a workflow replaces its older run. On Forgejo a failed job of
  the older run keeps the check red although a newer run passed: re-run the
  failed job.
- `mergeable` shows a conflict, but not a block by Forgejo's own branch
  protection. When branch protection blocks a pull request that the gate finds
  eligible, Forgejo refuses the merge: `forgejo_api_failed` is the `reason` of that
  pull request, and the run tries the next one ([A merge call that
  fails](#a-merge-call-that-fails)).
