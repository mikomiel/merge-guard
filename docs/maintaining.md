# Maintaining merge-guard

This page has the maintainer and release detail for this repository. If you want to send
a change, start with [CONTRIBUTING.md](../CONTRIBUTING.md).

## Public-content checks

Use Gitleaks 8.30.1. Verify the archive checksum pinned in
[checks.yml](../.github/workflows/checks.yml). Run this command from a clean, committed
task branch in a full clone. `checks` runs the same script.

```sh
bash scripts/scan_public_content.sh
```

It covers every Git blob, author, commit message and file name reachable from `HEAD`,
and the names, taggers and messages of all tags. It exits 2 with a message when the
checkout holds a `.gitleaksignore` file. Review the outgoing diff and messages for
project-specific identifiers before pushing.

### Public by construction

This repository is public and has no private counterpart. Do not paste material from a
private environment: host names, private addresses, container or ticket numbers,
customer names, credentials. The identifier scan fails on whole classes of that
material. Repository-specific patterns belong in an untracked `.estate-identifiers`
file, never in the tree.

## Required checks

`main` requires these contexts on the pull request's exact head, all strict:

| Context | What it proves |
| --- | --- |
| `checks` | The public-content scan passed, the release manifest matches the tree, and the lint and test suite passed. |
| `review` | `merge-guard review` published an approval for this exact head. |
| `dependency-review` | The change does not add a dependency with a known vulnerability. |

These contexts are enforced twice: GitHub branch protection requires them on the pull
request, and this repository's gate re-reads the subset in `.github/merge-guard.toml`
(`checks` and `dependency-review`) before its own merge. Both must agree with this
table; a missing or skipped check is a refusal, not a pass.

GitHub also holds the workflows of a first-time contributor until the maintainer
approves the run.

## What lands

A pull request lands only after an independent review approves the exact head and CI is
green on that same head. A new commit needs a new review and a new run. The branch must
be up to date with `main`.

This repository runs the gate on itself. `merge-guard review` publishes a `review`
status for each head, and `merge-guard merge` lands one eligible pull request per run
after re-reading the head, the required checks and the approval at that exact head. The
reviewer identity is the one named in `.github/merge-guard.toml`; a login rename does
not substitute for it, and an approval from before the latest commit does not count.
The review is started from the maintainer's side. An AI reviewer app or the maintainer
reviews it. The maintainer, or an agent session that works for the maintainer, reads the
change.

An allowlist in that file decides which paths may land through the gate. `README.md`,
`CHANGELOG.md` and `docs/**` are ordinary; `scripts/`, `tests/`, `.github/`,
`action.yml`, `requirements-dev.txt`, `pyproject.toml`, `merge_guard/` and
`release-manifest.json` are outside it. A change outside the allowlist, such as one to
the gate's own code or workflow or to the published closure, is merged after the review
by the maintainer, or by an agent session that the maintainer told directly to do it. Only
the maintainer merges a change from outside the project. A contributor does not merge
their own pull request. Agent sessions work through the maintainer's GitHub account, so
on GitHub the author and the person who merged are often the same account. The
independent part is the review, which another identity gives.

The gate never merges a pull request from a fork, also when it changes only documents:
the maintainer merges it. An approval by the maintainer must end with the line
`Reviewed-Head: <head SHA>`. For a first-time contributor GitHub also holds the
`review relay` run that this approval starts, and the status stays `pending`. Then open
the finished `review relay` run of the last push and choose "Re-run all jobs". It starts
the review workflow, which publishes the status.

## Releases

Releases use [release-please](https://github.com/googleapis/release-please) so the
version, the changelog and the tag cannot disagree. A merged release-relevant
conventional commit (`feat`, `fix` or `perf`) on `main` makes release-please open or
update one release pull request: it bumps `pyproject.toml` and
`merge_guard/__init__.py`, writes `CHANGELOG.md` and records the version in
`.release-please-manifest.json`. That update is observed after both a maintainer merge
and a merge by the repository's own automation. A `docs`, `chore` or `test` commit does
not by itself open a release pull request.

Merging the release pull request is the release decision, and only the maintainer merges
it. release-please then creates the tag and a draft GitHub Release. The tag starts
`.github/workflows/release.yml`, which checks the tag and publishes the draft
([release-actions.md](release-actions.md)). The tag is lightweight: never tag by hand
and never move a published tag. A tag or a release is not a deployment.

### The token

The workflow authenticates with a fine-grained personal access token stored as
`RELEASE_PLEASE_TOKEN`, with Contents and pull-request write on this repository. The
default `GITHUB_TOKEN` cannot be used: a pull request it creates does not trigger the
pull-request workflows, so the required checks would never run, and a merge it makes
suppresses the `push`-triggered run, which is why the merge workflow calls the release
workflow itself when its own run landed a pull request. A push made with `GITHUB_TOKEN`
has the same defect, so the push of the regenerated manifest (below) uses the personal
access token too.

### The release pull request

The release pull request always changes a path outside the ordinary allowlist, so the
gate never merges it: the maintainer merges it. It bumps `merge_guard/__init__.py`,
which is in the closure, so the same workflow regenerates `release-manifest.json` on the
release branch after release-please has written it
(`.github/workflows/release-please.yml`, [pin-bump.md](pin-bump.md)).

The job checks out the default branch only, so the only code it runs is code that review
has seen. The release branch is data: the job fetches that one ref, never checks it out,
reads its files with `scripts/release_manifest.py write --commit`, and builds one
commit, `chore(release): regenerate the release manifest`, with git plumbing on top of
the fetched head. It builds nothing when the manifest is already right.

Only the release-please action and the push step hold the token, and the push is a plain
push, never a forced one. The steps of one job share a runner, so no step that reads
what the release branch holds may hold the token.

The maintainer regenerates nothing by hand. The first `checks` run on a head that
release-please has just written fails and names the stale file; the run for the
regeneration commit is the one that counts. The release notes do not state the closure;
`release-manifest.json` owns it ([pin-bump.md](pin-bump.md)).

## Response expectations

This is a spare-time project with one maintainer. Expect an acknowledgement within a few
days, not an immediate review. A new commit restarts both CI and the review cycle.
