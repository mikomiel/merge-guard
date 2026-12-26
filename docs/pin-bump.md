# Pinning a release

If your workflows pin merge-guard with `uses:`, read
[Updating the action](#updating-the-action). That covers the gate
(`mikomiel/merge-guard@<sha>`), a release action
(`mikomiel/merge-guard/actions/release-<name>@<sha>`) and a reusable workflow.
The rest of this page is for a repository that copies the files.

A release in this repository is a tag on `main`. `v0.0.1` and `v0.0.2` are
annotated tags written by hand; from the first Release Please version onward the
tag is lightweight and is created when the release pull request merges. The tag
names the commit; [`release-manifest.json`](../release-manifest.json) at that
commit names the closure: the files a consumer copies, and nothing else, each
with a SHA-256 and a size. `scripts/release_manifest.py check` proves it
describes the tree it sits in, on every pull request and every push to `main`.

The manifest is the closure's only owner. `v0.0.1` and `v0.0.2` predate it, so
their closure is whatever their release notes state: `v0.0.1` is one file,
`scripts/assurance.py`, standard library only, and `v0.0.2` names no closure at
all. From the release that introduced the manifest onward, a release note does
not carry a closure, and a tag whose tree has no manifest is not consumable.

A closure can change between releases. This page describes the closure of the
current tree. The manifest at the tag you pin is the only list that counts, and
an older tag can list fewer files.

A consumer pins a release by copying that closure verbatim and recording, per
file, which release it came from. The copy is generated, never authored.

## Updating the action

Each version needs the new pin. This table shows what else changes for the gate. "-"
means nothing, and "pin only" means that no file needs another change. Read every row
from your version to the new one, then the linked sections: they also cover the
release actions, the classifier and your own code.

| Update to | Policy | Review workflow | Relay | Merge workflow |
| --- | --- | --- | --- | --- |
| [0.20.0](#from-0190-to-0200) | - | pin only | - | pin only |
| [0.19.0](#from-0180-to-0190) | - | pin only | - | pin only, but a person merges a pull request from a fork |
| [0.18.0](#from-0170-to-0180) | - | pin only | - | pin only |
| [0.17.0](#from-0160-to-0170) | - | pin only | - | pin only |
| [0.16.0](#from-0150-to-0160) | `carry_unchanged_diff = true` has no effect | pin only | - | pin only |
| [0.15.0](#from-0140-to-0150) | - | pin only | - | pin only |
| [0.14.0](#from-0130-to-0140) | - | pin only | - | pin only |
| [0.13.0](#from-0120-to-0130) | - | pin only | - | pin only |
| [0.12.0](#from-0110-to-0120) | - | pin only | - | pin only |
| [0.11.0](#from-0100-to-0110) | - | pin only | - | pin only |
| [0.10.0](#from-090-to-0100) | - | pin only | - | pin only |
| [0.9.0](#from-080-to-090) | `[` and `?` in `ordinary` are no wildcards | pin only | add `edited` and the `if` of the job | pin only |
| [0.8.0](#from-060-or-070-to-080) | - | pin only | - | pin only, but the description of the pull request becomes the commit message |
| [0.7.0](../CHANGELOG.md) | - | pin only | - | pin only |
| [0.6.0](#from-040-or-050-to-060) | `**` in `ordinary` only as a trailing `/**`, with no `*` before it | pin only | - | add `actions: read` |
| [0.5.0](#changes-that-need-no-action) | - | optional: copy the example without `pull_request_target`, together with the relay | optional: copy it together with the review workflow | pin only |

Versions 0.6.0 and 0.9.0 also change how jobs with one name count, so look at the names
of your CI jobs.

1. Get the commit of the new release:
   `gh api repos/mikomiel/merge-guard/commits/<new tag> --jq .sha`.
2. See what changed in the examples. In a clone of merge-guard, run
   `git diff <your tag> <new tag> -- examples action.yml`.
3. Do the checks below.
4. In one pull request, change every pin, and your workflows and policy as needed.
   A person merges it.
5. If you run the gate,
   [open a test pull request](setup.md#5-open-a-test-pull-request).

Each item below says who it concerns, how to check and what to change. Coming from an
older release, read every section from yours to the new one.

### From 0.19.0 to 0.20.0

The gate decides as before.

**New: your repository can call the fork scan.** It reads pull requests from forks
before you approve their CI ([fork scan](reusable-workflows.md#fork-scan)).

- Who: you get pull requests from outside contributors.
- Change: copy the example if you want it. Nothing else changes.

### From 0.18.0 to 0.19.0

**Changed: the gate never merges a pull request from a fork.** It refuses with
`pull_request_from_fork`, also when every changed path is on your allowlist. A deleted
fork counts too. The `review` status does not change: an approval still turns it green,
so a person can merge.

- Who: you let the gate merge pull requests from forks, or you have your own forge
  adapter.
- Check: `explain --pr NUMBER` on an open pull request from a fork gives the new code.
- Change: a person merges those pull requests. In your own adapter, the record of a pull
  request must carry `head.repo.full_name`. Without it the gate merges nothing.

### From 0.17.0 to 0.18.0

The gate decides as before. This point concerns the reusable public-content workflow.

**New: the rules in `blob-config` also read commit messages, names, paths and tag data.**
Before, they read raw blobs only. The default rules still read all of these, and an
exception in your file does not change that
([your own Gitleaks rules](reusable-workflows.md#your-own-gitleaks-rules)).

- Who: your workflow calls `reusable-public-content.yml` with `blob-config`, and that file
  has a rule of your own.
- Check: raise the pin in a pull request and read the result. Your rule can find old
  messages. Published history stays as it is, so correct the rule if a match is harmless.
- Change: nothing else.

### From 0.16.0 to 0.17.0

The gate decides as before. This point concerns the reusable public-content workflow.

**New: `check-identifiers` runs the built-in identifier check.** You need no copy of the
script, and a new pin brings new rules. The default is `false`
([public content in CI](reusable-workflows.md)).

- Who: your workflow calls `reusable-public-content.yml`, or your repository has a copy of
  `scripts/check_estate_identifiers.py`.
- Check: set `check-identifiers: true` in a pull request and read the result. The rules find
  more than before, also in old text.
- Change: when the check passes, delete your copy. If `identifier-script` names that copy,
  remove this input too. Keep it for a script with rules of your own.

### From 0.15.0 to 0.16.0

**Breaking: a new head always needs a new approval.** Before, the gate could keep an
approval when the new head had an identical patch. That rule is removed. The key
`carry_unchanged_diff` is deprecated, and an absent key now means `false`.

- Who: your policy has `carry_unchanged_diff = true`, or does not have the key.
- Check: `grep -n carry_unchanged_diff <path to your policy>`.
- Change: set `carry_unchanged_diff = false`, and review each new head. Keep the line until
  every workflow pins 0.16.0 or later: an older release reads an absent key as `true`.

**Breaking: the library functions have no parameter `carried`.** This concerns
`review_verdict`, `merge_blockers` and `merge_decision`.

- Who: your own code calls one of them with `carried`.
- Change: remove the argument.

### From 0.14.0 to 0.15.0

The gate decides as before and needs no new permission. Your files need only the new pin.

**New: the job summary of `merge` names linked issues to check.** After a merge, it names
those that the run did not close, or says that it could not read them
([the job summary](cli.md#the-job-summary)). This adds no request.

**New: `doctor` reports a workflow that keeps failing.** The code is
`setup_workflow_failing`: the newest 3 finished runs all failed or timed out. Cancelled and
skipped runs do not count. The result also has the new key `last_success_at` ([a stopped gate](troubleshooting.md#the-gate-stopped)).
It reads the same runs, with `Contents: read` and `Actions: read` as before.

- Who: a program or a scheduled job of yours reads the result of `doctor`.
- Check: run `doctor` once with the new version. It now judges only finished runs, and a
  finished run without a usable time makes `workflows` `not_checked`.
- Change: accept the new key and the new code.

**New: more library functions.** [Proofs from the commits](git-proof.md) and
[an answer on whether to start a review](ci-evidence.md#start-a-review-before-the-full-ci).
The gate uses neither.

- Who: you copy the closure into your own repository.
- Change: copy it from the tag again. It has one more file, `merge_guard/git_proof.py`,
  which `batch` imports.

### From 0.13.0 to 0.14.0

No action needed. The gate decides as before.

**New: the rules for CI evidence are a library.** No command uses it yet
([CI evidence](ci-evidence.md)).

- Who: you copy the closure into your own repository.
- Change: copy it from the tag again. It has one more file, `merge_guard/evidence.py`.

### From 0.12.0 to 0.13.0

The gate needs no change in your files. This point concerns programs that read the output of
`explain`.

**`explain` names the checks that block.** A blocker about check runs has the new field
`checks`, and can have `state`. With a `state`, `cause` and `next_action` are the texts of
that state ([why a pull request does not merge](cli.md#why-a-pull-request-does-not-merge)).

- Who: your program compares a whole blocker or its texts, or reads each `state` as a state
  of `pull_not_ready`.
- Change: accept the new fields, and branch on `code`, which stays the same.

### From 0.11.0 to 0.12.0

No action needed. The gate still squashes.

**New: the gate can make a merge commit.** The key is `[repository] merge_method`
([the merge commit](cli.md#the-merge-commit)).

- Who: you want `merge_method = "merge"`.
- Change: raise the pin first, or raise it and add the key in one pull request. An older
  release refuses the whole policy with `policy_unknown_field`.
- Check: run `doctor` with the new key. It then runs `merge_commit` in place of
  `squash_merge` ([the setup check](cli.md#the-setup-check)).
- Go back: remove the key together with the pin.

### From 0.10.0 to 0.11.0

The gate needs no change in your files. These points concern programs that read its output.

**A refusal says what to do next.** The JSON object of a refusal also has `cause` and
`next_action`, and stderr can end with a new line `merge_guard_next: ...`.

- Who: your program reads the last line of stderr.
- Change: read the first line, which stays the same, or `error` in the JSON object.

**`doctor` also checks the merge methods and the bypass lists of rulesets.**

- Who: a program or a scheduled job of yours acts on `ok`, `problems` or `not_checked`.
- Check: run `doctor` once with the new version. The new check `ruleset_bypass` can be
  `not_checked`, and then `ok` is false, when the gate depends on a ruleset that your token
  cannot change ([the setup check](cli.md#the-setup-check)).

**An answer of the wrong shape is refused with a code.** Before, some ended in a
traceback, or a person without a readable permission silently did not count.

- Who: you have your own forge adapter.
- Change: `branch_head` raises `ApiError("invalid_head")` when the answer names no commit.
  After a merge, the adapter also checks that the base branch is still the expected one.

### From 0.9.0 to 0.10.0

**`release-finalize` expects every wheel of the run on PyPI.** Before, PyPI had to serve
exactly one wheel and one sdist. Now it must serve each wheel that the run built for the
project, and the sdist if there is one. One wheel with one sdist works as before.

- Who: you set `pypi-project`, and a run has one more wheel of that project that you do
  not upload to PyPI.
- Change: upload that wheel too, or leave it out of the `release-*` artifacts.

### From 0.8.0 to 0.9.0

**An approval counts only after the last base change.** A pull request that gets
another base branch after its approval becomes `pending` with
`approval_before_base_change`, and needs a new approval
([what an approval proves](trusted-relay.md#what-an-approval-proves)).

- Who: you have a workflow with `mode: review` or `mode: merge`.
- Check: compare your `review-relay.yml` with
  [the example](../examples/review-relay.yml).
- Change: copy the new trigger type `edited` and the `if` of the job. Without them the
  gate still refuses to merge, but it corrects the `review` status only at its next run,
  for example on the schedule.
- On Forgejo, the token now also needs the scope `read:issue`. Without it, a pull
  request whose approval would count cannot be read.
- Your own code: a forge adapter needs the method `base_changed_at`, and each snapshot
  for `review_plan` needs the key `base_changed_at`. A direct call of `review_verdict` or
  `merge_decision` must pass that time: the default `None` means that the base never
  changed.

**On GitHub, every job of one name in a workflow run counts.** Before, the newest job
of the name decided. A re-run still replaces the older result. On Forgejo nothing changes.

- Who: one of your workflows has two jobs that show the same name, for example a matrix
  with a fixed `name:`.
- Check: the command below prints each name that one workflow run has more than once.
  Use the head commit of a recent pull request. Do not use `gh pr checks`: it hides the
  repeated name.
- Change: for a name in `required_checks`, each job must succeed, and a skipped one is
  not enough. If one of them is always skipped, the gate refuses with
  `required_check_not_success` and a re-run does not help: rename one job.
- Your own code: `latest_check_runs` returns a list, not a dictionary. A forge adapter
  leaves out the runs of an older attempt, because runs of one check suite no longer
  replace each other.

```sh
gh api --paginate "repos/<owner>/<repo>/commits/<head>/check-runs?per_page=100" \
  --jq '.check_runs[] | "\(.check_suite.id) \(.name)"' | sort | uniq -d
```

**Only `*` is a wildcard in `[paths].ordinary`.** `[`, `]` and `?` now stand for
themselves in every segment.

- Who: an entry has `[` or `?` in a segment that also has `*`.
- Check: `grep -nE '[][?]' <path to your policy>`, and look at the entries of `ordinary`.
- Change: write one entry for each path that you meant. For many files, `*` can replace a
  form such as `[!.]*`, but it also matches names that start with a dot. Then a hidden file
  merges without a person: let a required check refuse such names.

**`release-finalize` refuses a repeated file name.** Two `release-*` artifacts that hold
a file with one name now stop the release with `file_duplicate`, also when the files are
identical. Before, only one of them was attached.

- Who: you use `release-finalize`, and more than one job uploads a `release-*` artifact.
- Check: look for a file that each of these jobs adds, such as a licence.
- Change: upload that file from one job only, or give each copy its own name.

**`doctor` checks more settings.** It can now name a problem in a repository that it
called healthy before: the exact repository name, squash merging, and a protection that
administrators can bypass or that allows a force push or a deletion. It is advice and
stops nothing ([the setup check](cli.md#the-setup-check)).

### From 0.6.0 or 0.7.0 to 0.8.0

**The gate writes the text of the squash commit.** The title is the title of the pull
request with its number, and the message is its description
([the exact rules](cli.md#the-squash-commit)). Before, GitHub made the text from your
repository settings, often from the messages of the commits on the branch.

- Who: you have a workflow with `mode: merge`. There is no setting to keep the old text.
- Check: does something read the commits on your base branch, such as a release tool, a
  changelog, or a rule that needs `Signed-off-by:`? Do you use a pull request template?
- Change:
  - Write each footer that the commit needs in the description of the pull request. A
    footer that is only in a commit on the branch does not reach the base branch.
  - The credit of co-authors is gone: no `Co-authored-by` line reaches the commit.
  - Text in a template, HTML comments included, becomes part of the commit.
- Your own code that calls `merge` of a forge adapter now also passes the title and the
  message.

**Release Please now reads the description.** This was checked with the parser of
Release Please 17.13.1. Another release tool can read the text differently.

| You want | Write in the description |
| --- | --- |
| A footer that works | `BREAKING CHANGE: <text>` or `Release-As: <version>` at the start of a line. `feat: <text>` as a paragraph of its own adds a changelog entry |
| To mention a footer without effect | Use inline code. A line that starts with a bare `BREAKING CHANGE:` works in a fenced code block too. Never write the form with a hyphen, `BREAKING-CHANGE:`. It works anywhere, inline code included |
| To repair a merged pull request | Before the release pull request merges, add the block below to the description of the merged one. At its next run Release Please reads the block instead of the commit, unless you set `ignore-pull-request-overrides` |

```text
BEGIN_COMMIT_OVERRIDE
fix: the title that the changelog needs
END_COMMIT_OVERRIDE
```

**A refusal also prints a JSON object on stdout.** Before, most refusals left stdout empty.

- Who: your own script runs the command line, and it takes an empty stdout as a refusal
  or any JSON as a success. A workflow that only uses the action needs no change.
- Check: search your scripts for `merge_guard.py`.
- Change: read the exit code. The object of a refusal has the key `error`, and its
  `result` can be `null` ([the output](cli.md#output)).

**A dry run of `merge` decides every open pull request.** Before, it stopped at the first
one that it would merge.

- Who: your own script reads the output of `merge` without `--apply`. A run with
  `--apply` does not change.
- Check: does the script expect at most one `eligible: true`, or take the last entry?
- Change:
  - Take the first entry with `eligible: true`. That is the one that `merge --apply` takes.
  - Expect exit 1 when the base branch cannot be read, also when an older pull request is
    eligible. The decisions are still in `result`. Only an explicit request gives none.
  - The run makes more requests: see [the dry run of a merge](cli.md#the-dry-run-of-a-merge).

### From 0.4.0 or 0.5.0 to 0.6.0

**The merge workflow needs `actions: read`.** The changelog does not list this.

- Who: you have a workflow with `mode: merge`. The `examples/request.yml` of 0.5.0
  already grants it.
- Check: the `permissions` block of your merge workflow.
- Change: add `actions: read`. When one job name has runs in several check suites
  and one of them is not a success, the gate reads which workflow each run belongs
  to. Without that read an older red run still counts, and a reopen or a dispatch
  does not recover. A public repository answers without the grant. A private one is
  expected to need it; this was not tested.

**Jobs with one name in two workflows count separately.** The changelog does not mark
this as breaking.

- Who: two of your workflows have a job with the same name.
- Check: `gh pr checks <number>` on a recent pull request shows one name twice.
- Change: rename one job, or make sure that each succeeds. For a required name a
  skipped run is not enough
  ([check runs with one name](cli.md#check-runs-with-one-name)).

**`**` in `[paths].ordinary`.** Only a trailing `/**` is accepted, with no `*`
before it.

- Who: an entry has `**` elsewhere, or a `*` before a trailing `/**`, as in
  `DIR/*/**`.
- Check: in a clone of merge-guard at the new tag, run
  `python3 scripts/merge_guard.py status --forge github --policy <path to your policy>`.
  A refused policy prints `policy_ordinary_paths_invalid` and exits 2 before any
  forge call.
  An accepted policy makes the command read your repository; it writes nothing.
- Change: write `DIR/**` for everything under `DIR`. In an entry without a trailing
  `/**`, replace `**` with `*`: 0.4.0 and 0.5.0 matched it as one level too. They
  matched `DIR/*/**` only under a directory whose name is `*`, so each directory that
  you name in its place is a new permission. Both accept the new forms, so you can
  change the policy first.

**The classifier refuses input that it accepted before.**

- Who: you use `scripts/assurance.py`. Coming from 0.4.0, also read
  [Bumping](#bumping): a call without rules is refused.
- Check: with the new release of the script, run
  `python3 scripts/assurance.py --rules <your rules> </dev/null`. In your
  repository, run `git -c core.quotePath=false ls-files | grep '^"'`.
- Change: correct the entry that `rules_entry_invalid` names. Pass paths as
  [the classifier rules](classifier-rules.md#listing-the-changed-paths) say. A name
  that Git still quotes is refused: rename the file.

**`release-finalize` takes only `true` or `false` for `files`.**

- Who: you use the [release actions](release-actions.md), new in 0.5.0.
- Check: each `files:` value in your release workflow.
- Change: write `"true"` or `"false"`. A value such as `True` is refused.

**The public-content workflow also scans file names and tags.**

- Who: you call [reusable-public-content.yml](reusable-workflows.md), new in 0.5.0.
  Your `identifier-script` now also gets the tag data.
- Check: in a full clone with all branches and tags, run your own rules on the
  output of the two commands that the workflow uses:

  ```sh
  git -c core.quotePath=false log --all HEAD --format='%an %ae %cn %ce%n%B' \
    --name-only --no-renames --diff-merges=first-parent
  git for-each-ref refs/tags \
    --format='%(refname:short) %(taggername) %(taggeremail)%0a%(contents)'
  ```

- Change: resolve each match before you raise the pin.

### Changes that need no action

- A failure on one pull request no longer stops a merge run. A run that merged
  one of the others exits 0: read the decisions in its output, not only the exit code.
- Coming from 0.4.0: the example review workflow no longer uses
  `pull_request_target`. The engine still accepts it. To move, copy
  `examples/review.yml` and `examples/review-relay.yml` in one pull request, with
  your `base_branch`. Without the new relay a new head gets no status until your CI
  ends or the schedule runs.
- [Explicit requests](trusted-relay.md#explicit-requests) and
  `require_app_approval` are new in 0.5.0. Both are off until you set them.

### Roll back

Restore the old pins and workflows in one pull request. The policy depends on the
release that you return to. A policy with the new `ordinary` forms can stay for each.

- **0.11.0 or older:** remove `merge_method`, also with the value `"squash"`.
- **0.7.0 or 0.6.0:** change nothing in the policy. GitHub makes the text of the squash
  commit again.
- **0.5.0:** remove no policy key. It knows each key that 0.6.0 knows.
- **0.4.0:** remove `require_app_approval` and `request_sender_id` in the same pull
  request. 0.4.0 refuses the whole policy with `policy_unknown_field` when one is
  there, even with the value `false`.
  - Without `require_app_approval`, an approval of a verified maintainer counts
    again, not only the approval of the App.
  - Without `request_sender_id`, the gate is a queue again: it merges with no
    request. If you set it, first follow the roll back steps of
    [explicit requests](trusted-relay.md#explicit-requests).

## Switch the gate off

Do the first step first, also when the gate itself is broken. While the branch requires
the status `review`, nothing merges without the gate, and deleting its workflows does
not change that.

**After step 1 no approval is needed.** With the protection from the setup guide, only your
other required checks still protect the branch: anyone with write access can merge a
green pull request, on every path. If no required check is left, they can also push
straight to the branch. To keep a review, first turn on "Require a pull request before
merging" with at least one approval, and dismiss stale approvals.

1. Remove the required status of the gate. In this section, replace `main` and `review`
   when `base_branch` or `gate_context` in your policy has another value. For the classic
   branch protection, a person with admin rights runs this:

   ```sh
   gh api -X DELETE \
     repos/OWNER/REPO/branches/main/protection/required_status_checks/contexts \
     -f 'contexts[]=review'
   ```

   The answer lists the checks that are still required. For a ruleset, open the
   repository settings, Rules, Rulesets, and remove `review` from the required status
   checks. An organization ruleset is in the settings of the organization. If both a
   classic protection and a ruleset require it, change both.
2. Stop the workflows, with the file names from your policy. If the merge workflow calls
   a release or a deployment, give that workflow another trigger first:

   ```sh
   gh workflow disable merge-guard-merge.yml -R OWNER/REPO
   gh workflow disable merge-guard-review.yml -R OWNER/REPO
   ```

3. To remove the gate for good, delete these four files in one pull request:
   `merge-guard-merge.yml`, `merge-guard-review.yml` and `review-relay.yml` in
   `.github/workflows/`, and `.github/merge-guard.toml`. If your policy has other names in
   `merge_workflow` or `review_workflow`, delete those files instead.

To switch the gate on again, first restore the files if you deleted them. Then enable the
workflows with `gh workflow enable`, require `review` from GitHub Actions again
([step 4 of the setup](setup.md#4-merge-the-files-then-protect-the-branch)), and run
[`doctor`](cli.md#the-setup-check).

## The closure

The closure is the classifier plus the package:

| Files | What they are |
| --- | --- |
| `scripts/assurance.py` and `scripts/reference-rules.toml` | The classifier, and an example rule set. The classifier needs a rule set from its caller and reads the example only when a caller passes it. |
| Every file under `merge_guard/` | The package: the engine, the forge port with its GitHub and Forgejo adapters, the policy and the command line. |
| `scripts/merge_guard.py` | The launcher of the command line. It puts the directory above `scripts/` on the import path and calls `merge_guard.cli`. |

The manifest's `entrypoints` lists what a consumer runs or imports: the
classifier, the launcher and the package's command line. Read the list in the
manifest, not here. Every other closure file is something an entrypoint needs.

A test keeps the package whole. `tests/test_release_manifest.py` fails, and names
the file, when a file committed under `merge_guard/` has no manifest entry. A
package file can therefore never be released outside the closure.

These stay outside the closure:

- **The action.** A consumer runs `uses: mikomiel/merge-guard@<sha>`, pinned to
  the commit a tag names. GitHub resolves that tree directly, so `action.yml` and
  the helper it runs for its `merged` output and its job summary,
  `scripts/merge_guard_envelope.py`, are consumed by ref. That is deliberate rather
  than an omission. Add them to
  the closure only as a new release decision, never as a manifest refresh. The
  release actions under `actions/` are consumed in the same way
  ([release-actions.md](release-actions.md)).
- **The development tools** `scripts/check_estate_identifiers.py` and
  `scripts/release_manifest.py`. No entrypoint imports or runs either.
- `tests/`, the workflows, the policy file `.github/merge-guard.toml`,
  `examples/` and `docs/`.

**Python.** The closure needs Python 3.11 or later. `scripts/assurance.py` and
`merge_guard/cli.py` import `tomllib`, which arrived in 3.11, and `pyproject.toml`
declares `requires-python = ">=3.11"`. The closure needs no third-party Python
package. The GitHub adapter runs the `gh` command; the Forgejo adapter uses the
standard library only. The action installs Python 3.12 for itself. A consumer
that runs the closure supplies its own interpreter: the closure carries none.

**Layout.** A consumer mirrors repository paths under its vendor root. A file the
manifest lists as `scripts/assurance.py` lands at
`<vendor root>/scripts/assurance.py`, never at `<vendor root>/assurance.py`. Do
not flatten the tree. `scripts/merge_guard.py` finds the package at `merge_guard/`
beside `scripts/`. `assurance.py` reads no file of its own: it needs a rule set
from its caller, as `--rules FILE` or `rules=`, and `reference-rules.toml` is an
example of one. The launcher is the runnable form of the command line: with the
vendor root `vendor/merge-guard`, it runs as
`python3 vendor/merge-guard/scripts/merge_guard.py <mode>`. Do not run
`merge_guard/cli.py` as a file: it uses relative imports and fails with
`ImportError`. To call the command line in process, put the vendor root on
`sys.path` and import `merge_guard.cli`. If `<vendor root>/scripts` is also on
`sys.path`, for `import assurance`, the vendor root must come before it. With
`scripts/` first, `scripts/merge_guard.py` is found as the module `merge_guard`,
shadows the package, and `import merge_guard.cli` fails. [`cli.md`](cli.md) owns
the command line's arguments and [`classifier-rules.md`](classifier-rules.md) owns
the classifier's.

## The procedure

A vendoring script automates steps 1 to 4. It reads the closure from the manifest
at the tag, never from a list of its own, and it refuses a tag, version, size or
digest that does not match. Step 3 says when a version can be compared.

1. **Read the tag, not the branch.** `git rev-parse <tag>^{commit}` must name the
   commit the release names, and `git show <tag>:release-manifest.json` must
   resolve. If either fails, stop: the tag is not the release. A tag that
   resolves to a different commit than the pin records is a mismatch: refuse it.
2. **Take the closure from the manifest.** Read the manifest from that commit.
   Refuse it unless `schema` is `release-manifest.v1` and `product` is
   `mikomiel/merge-guard`. Refuse a listed path that is absolute, contains `..` or
   a backslash, or would leave the vendor root. Copy every listed file from that
   commit to `<vendor root>/<path>`, and refuse a copy whose size or SHA-256
   differs from the manifest's. A file the manifest does not list is not part of
   the release, whatever `tests/`, the workflows or the policy file carry.
3. **Check the version.** The manifest names no version, so the tag is the
   version, and step 4 records the tag. When the manifest lists
   `merge_guard/__init__.py`, `__version__` in the copied file must also be the
   tag without its leading `v`: refuse the pin if it is not. When the manifest
   does not list that file, there is no second value to compare, and the tag
   alone is the version. The manifests of `v0.1.0`, `v0.2.0` and `v0.2.1` are
   such cases: they list the classifier only.
4. **Record the pin.** One manifest beside the copy, holding the product, the
   version, the source commit, and for each file its source path and its
   SHA-256. Generate the digests with `sha256sum`; do not type them, and commit
   the manifest with the copy so the record and the bytes move together.
5. **Enforce it in your own checks.** The check must compare the tree against the
   manifest in both directions: a file whose digest differs, a file the manifest
   names and the tree lacks, and a file the tree carries and the manifest does
   not are three separate failures, each naming the file.
6. **Run your suite against the pinned copy** before you remove anything. A
   release is consumable when your tests pass on a clean checkout with no
   `PYTHONPATH`, symlink or path dependency on a checkout of this repository.
7. **Then remove the superseded implementation** and leave the retained
   entrypoint that delegates to the pinned copy.

## Regenerating the manifest

The manifest is generated, so the order matters. Commit the source or
declaration change first, with the old manifest still in place; then run the
generator at the repository root and read what it prints:

```
python3 scripts/release_manifest.py write
```

With no arguments it regenerates every declared path. With paths it replaces
the closure with exactly those files, so a path has to be chosen, not inferred:
to add a file, pass every path that stays and the new one. The generator reads
the committed blobs, not the working tree, and it refuses a declaration it cannot
explain instead of dropping it. Commit the regenerated `release-manifest.json` on
its own, so the closure change is the diff a reviewer reads, and run the same
check the workflow runs:

```
python3 scripts/release_manifest.py check
```

Do not edit a digest or a size by hand: the check compares the manifest with the
committed blobs, and a hand edit fails it with the file named.

To read a commit that is not checked out, pass `--commit REV` before any paths.
`check --commit REV` runs the same check on that commit. `write --commit REV`
prints the regenerated manifest on standard output and writes no file. Both take
the declared manifest, the tree and every blob from that commit, and nothing of
it reaches the working tree. The release workflow uses this on the release
branch. A person rarely needs it.

A change to any closure file changes its digest, so the same pull request
regenerates the manifest, as its own commit. Two cases are easy to miss:

- **A new package file.** The test above fails until the file has an entry.
- **Every release pull request.** Release Please bumps `__version__` in
  `merge_guard/__init__.py`, and that file is in the closure, so its digest
  changes with the version. The workflow `.github/workflows/release-please.yml`
  regenerates the manifest, so nobody runs `write` by hand for this. It is one
  job. It runs the Release Please action, finds the open release pull request,
  and checks out the default branch only. The release branch is data: the job
  fetches that one ref and never checks it out. It runs `write --commit` from
  the default branch, which reads the closure files and the declared manifest
  from the fetched commit and prints the new manifest. The job builds a commit
  on top of the fetched head with git plumbing, `release-manifest.json` alone,
  as `chore(release): regenerate the release manifest`, and runs `check
  --commit` on it. The last step holds the token and sends the commit as a plain
  push, never a forced one. When Release Please updates the pull request it
  rewrites the branch and drops that commit, and the same run regenerates it. A
  run on a branch that is already correct commits nothing. The first `checks`
  run on a head that Release Please has just written fails and names
  `merge_guard/__init__.py`; the run for the regeneration commit is the one that
  counts, and that head needs its own review. If the push fails, for example
  because the branch moved after the fetch, run the `release-please` workflow
  again with `workflow_dispatch` on the default branch: it regenerates only when
  the manifest is stale.

## What the pin guarantees

Provided the manifest's digests were taken from the verified release commit,
matching digests show that the vendored files are byte-for-byte the ones that
release published. They do not establish correctness, and they do not
authenticate provenance on their own: the tag and the release manifest are what
make the baseline mean anything.

## Bumping

A bump is the same procedure with a different tag. Nothing is edited in place:

- a hand-edited vendored file is a defect, not a local optimisation;
- raising the recorded version without regenerating the digests is worse than not
  bumping, because the manifest then attests to something that was never
  published;
- carrying both an authored copy and a vendored copy at the same time is the one
  state to avoid, because which one runs becomes a matter of import order.

A larger closure makes a bump larger to review. To see which closure files
changed, run `git diff <old tag> <new tag> -- release-manifest.json`. The digest
check keeps the copy itself mechanical.

The first bump to a release whose manifest lists the package also fixes the
classifier's place. A consumer that kept the classifier flat, at
`<vendor root>/assurance.py`, moves it to `<vendor root>/scripts/assurance.py`,
where the manifest lists it, and changes its loader in the same bump. The
classifier needs no file beside it.

The first bump past v0.4.0 removes the classifier's default. A call that gives
no rules is refused. Its `reference-rules.toml` becomes an example layout, and
two of its rule ids are renamed
([docs/classifier-rules.md](classifier-rules.md#the-reference-set)). What you see
depends on how you called the classifier before the bump:

- **No rules.** You ran the script without `--rules`, or called a function with
  `rules=None` or without `rules=`. Before the bump, the call classified against
  the old layout. Now the script prints `merge_guard_refused: rules_required: ...`
  on stderr, prints no rows and exits 2, and a function raises `RulesRequired`, a
  subclass of `RulesUnusable`, which is a `ValueError`.
- **The vendored file.** You passed `--rules` or `rules=` with the vendored
  `reference-rules.toml`. Nothing is refused and nothing fails: the script exits 0
  and prints fewer rows, and a path that your old rule file put in C1 takes the
  C2 default, because the file is now the example layout.
- **Your own file.** Nothing changes.

If you called the classifier in either of the first two ways, take these steps:

1. **Keep your rules.** In a change of its own that merges before the bump, copy
   the `scripts/reference-rules.toml` that you vendored at v0.4.0 to a path
   outside the vendor root, so that a bump cannot replace it. The copy keeps your
   classes and rule ids, and the bump finds it on the base branch, where step 3
   reads it.
2. **Pass that file.** After the bump, pass it with `--rules FILE` or `rules=` on
   every call. Do not pass the vendored `reference-rules.toml`: after the bump it
   is the example layout.
3. **Protect that file.** Read it from the base branch, as
   [Supplying a rule file](classifier-rules.md#supplying-a-rule-file) says, and
   keep a C1 rule for its own path, as
   [A worked example](classifier-rules.md#a-worked-example) shows.
4. **Check the result.** Classify one path that only your own C1 rules match, and
   confirm that it is still C1 with the same rule id. Do not use a path like
   `repos.yaml` for this: the example layout has a rule for it too, so the check
   would pass even if you passed the wrong file.

**From v0.1.0.** In v0.1.0 the rules were in the Python code of the classifier.
There was no rule file, no `--rules` and no `rules=`, and the manifest lists
`scripts/assurance.py` alone. If you bump straight from v0.1.0, you have no
`reference-rules.toml` to copy aside, and every call that you make gives no
rules, so each is refused until you pass a file. Take the file from a release
that ships it:

1. **Take the file from a verified tag.** Read the tag and its manifest as steps 1
   and 2 of the procedure say. `v0.2.0` is the first release that ships
   `scripts/reference-rules.toml`: it moved the rules out of the code into that
   file, with the same rule ids. `v0.4.0` carries the same bytes, so take the file
   from either tag. Do not take it from the release that you are bumping to: there
   it is the example layout.
2. **Land it before the bump.** Copy it to a path outside the vendor root, so
   that a bump cannot replace it, in a change of its own, and merge that change
   before the bump. Step 3 reads the file from the base branch: a file that the
   bump itself adds is not there yet, so the classifier cannot read it and
   refuses, and reading the copy in the bump's own pull request instead would let
   that change choose the policy that classifies it.
3. **Pass it on every call.** Give each call `--rules FILE` or `rules=`. Read the
   file from the base branch and keep a C1 rule for its own path, as step 3 of the
   list above says.
4. **Check it against the classifier you now run.** Classify a path that only a
   C1 rule of that file matches, with `--rules` naming the copy, and confirm that
   it is C1 with the rule id you expect. Then run the same command without
   `--rules` and confirm the refusal. Do not use a path like `repos.yaml` for the
   first run: the example layout has a rule for it too, so the check would pass
   even if you passed the wrong file.

## Bumping this repository's own gate

This repository runs its own gate, and the release is pinned in one line:
`uses: mikomiel/merge-guard@<sha>  # <tag>: <text>` in
`.github/workflows/merge-guard-review.yml`. A bump is one edit of that line: the
40-hex SHA and the tag in the trailing comment. Change the same SHA in
`tests/test_policy.py`, which names the release that the review workflow must run.

The merge workflow runs the checked-out tree (`uses: ./`) and carries no pin.
The files under `examples/` keep the all-zero placeholder by design: a consumer
replaces it with a real release ref.

`tests/test_release_config.py` proves the pin is consistent: it is the only
`mikomiel/merge-guard@` reference in `.github/workflows/`, the ref is 40
lowercase hex, and the SHA is the commit the comment tag names. The test needs
the tag in the clone, so run `git fetch --tags` first if it fails. CI checks out
with full history for the same reason.

## Rolling back

Restore the previous implementation from your own history, delete the vendor
tree, and put the manifest and the check back with it: a check that still looks
for files you have deleted reports them missing, and an entrypoint that still
delegates has nothing left to delegate to. The earlier release remains
available; a pin is not a migration.
