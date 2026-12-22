# merge-guard

Bind a merge to a review decision and a CI verdict taken on the **same exact
head**.

merge-guard is a pre-merge gate. It refuses a merge unless the review and the
CI result both belong to the commit being merged, and it names the rule that
refused. The first public release is a walking skeleton — the change
classifier and the check profile it selects — and the rest of the gate follows.

## Status

Pre-release. `v0.0.2` is current: it carries the approval rule — an approval
counts only if the review could have seen the head — and the [release
notes](https://github.com/mikomiel/merge-guard/releases/tag/v0.0.2) state what
that still does not prove. `v0.0.1` released the change classifier as one
standard-library file. There is no package and no container image.

The composite action is installable today and pinned by commit SHA — see [Use it
in a repository](#use-it-in-a-repository). This repository runs that same gate on
its own pull requests; `.github/merge-guard.toml` is its policy.

## Design principles

- **Evidence is bound to a revision.** A green run for another commit is not
  evidence for this one.
- **Refusals are named.** Every refusal carries a stable code, so a caller can
  branch on it without parsing prose.
- **Fail closed.** Missing CI, an unreadable forge or an ambiguous verdict is a
  refusal, never a pass.
- **One owner per fact.** The classifier owns the rule that a path needs a
  stronger check; nothing else copies that list.


## Use it in a repository

1. Copy `examples/merge-guard.toml` to `.github/merge-guard.toml` and replace
   every placeholder: `OWNER/REPO`, `REVIEWER[bot]`, its numeric `reviewer_id`,
   `CHECKS`, the workflow file names and the ordinary-path allowlist.
2. Add `review.yml`, `review-relay.yml` and **one** of `merge.yml` (queue) or
   [`request.yml`](docs/trusted-relay.md#explicit-requests) (App requests only)
   from `examples/`. The policy defaults name
   `merge-guard-review.yml` and `merge-guard-merge.yml`; `review-relay.yml` is
   the no-op relay and has no policy entry. Pin `mikomiel/merge-guard` by 40-hex SHA, and replace
   the placeholder values each file names at the top: the base branch, your CI
   workflow's display name, and the policy placeholders.
3. Grant them the permissions each file declares and nothing more. The gate
   status is written by `github-actions[bot]`; the `token` input cannot change
   that identity, and a status from any other creator is refused. Give your CI
   workflow a `workflow_dispatch` trigger as well, but only if every required
   check runs under it: a dispatch restores just the checks that workflow
   produces ([docs/troubleshooting.md](docs/troubleshooting.md)).

Read [docs/trusted-relay.md](docs/trusted-relay.md) before changing the
triggers: the relay is what makes the writes trustworthy.

A release is consumed as a pinned, generated copy rather than a dependency
upgrade. [release-manifest.json](release-manifest.json) at the tag names the
closure and each file's SHA-256; [docs/pin-bump.md](docs/pin-bump.md) is the
procedure: what a release guarantees, how to record the pin, how to bump it, and
the states to avoid. Release Please opens one release pull request for the
release-relevant commits on `main`; merging it bumps the version, writes the
changelog and creates the tag.

The action inputs, the command line, the JSON output, the exit codes and the
policy schema are one contract: [docs/cli.md](docs/cli.md). It is the file to
read before building anything on top of the gate.

The policy file names its forge with `forge` in `[repository]`. The action is
the GitHub surface and names GitHub itself, so a policy file without the key
keeps working there; the command line refuses a run that names no forge. The
command line also reads a Forgejo repository and reaches the same verdicts, but
it does not write to Forgejo in this release. [docs/cli.md](docs/cli.md#forgejo)
covers the setup and the limits.

The classifier's rules are data, and it has none of its own. A rule set is
required: pass it as `scripts/assurance.py --rules FILE`, or in process as
`rules=load_rules(path)`. A call that gives none is refused, not classified. The
script prints `merge_guard_refused: rules_required: ...` on stderr, prints no
rows and exits 2, and the functions raise `RulesRequired`. It also refuses a file
it cannot use. `scripts/reference-rules.toml` ships as an example layout to pass
explicitly, as `--rules scripts/reference-rules.toml`; nothing reads it unless you
pass it. In v0.4.0 and every release before it, a call that gave no rules was
classified against the layout of the repository the classifier was extracted
from, so a caller that relied on that now sees the refusal and supplies its own
file ([docs/pin-bump.md](docs/pin-bump.md#bumping) has the steps).
[docs/classifier-rules.md](docs/classifier-rules.md) documents the format and
every refusal reason, with a worked example in `examples/classifier-rules.toml`.

## Publish a release

The repository also ships four composite actions that publish a release from a
tag: a Python package, a container image and the files of the GitHub Release.
They bind the published bytes to the tagged commit, as the gate binds a merge to
the reviewed one. Start from [`examples/release.yml`](examples/release.yml);
[docs/release-actions.md](docs/release-actions.md) has the setup, the refusals
and the recovery.

## Carried approvals

Required branches-up-to-date stays on, so a base advance normally invalidates
an exact-head approval. When a person updates the branch, the engine carries
the configured reviewer's latest approval from the previous head **only if the
pull request's own patch is identical**: same files, same statuses, same patch
text, renames included. A changed hunk, an extra file, a conflict-resolution
merge that changes the patch, or a file whose patch GitHub does not return
(binary or too large) means no carry-over. The published status says
`approved at <old head> (carried, unchanged diff)` so the reviewer is visible.

Carry-over is a policy choice, not a fixed rule. `carry_unchanged_diff = false`
in `[review]` turns it off, and then an approval binds to the commit it was given
for: an identical patch on a new head inherits nothing and needs its own
approval. It defaults to `true` so a consumer that already relies on it keeps the
behaviour it pinned.

The key is **deprecated**. A refresh rule that also proves the reviewed files are
unchanged replaces it, and that release removes the key; until then it is
accepted, and [docs/cli.md](docs/cli.md) records the removal as a breaking
change.

## Development

The gate is Python, standard library where it can be, so a forge integration
adds a client rather than a runtime. CI runs the public-content scan now, and
lint and tests once there is code:

```
python3 scripts/check_estate_identifiers.py
```

See [CONTRIBUTING.md](CONTRIBUTING.md). When a pull request cannot merge and the reason is not obvious, [docs/troubleshooting.md](docs/troubleshooting.md) covers the missed-trigger case and what the gate's status descriptions mean.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
