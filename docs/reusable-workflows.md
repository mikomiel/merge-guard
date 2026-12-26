# Reusable checks for public repositories

This page starts with the two checks of a pull request. The [fork scan](#fork-scan)
has a section of its own.

Pin both workflows to a reviewed 40-character commit SHA. Give each caller
only `contents: read`. Never pass secrets. The scanner accepts `pull_request`
and `push` events only. On a pull request it checks out GitHub's test merge
and verifies both parents against the event before scanning history.
The dependency job reads both refs from the PR event and requires no
checkout. Keep the caller, scanner settings and
checker scripts under human review. See [GitHub's reusable workflow guide](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows).

```yaml
jobs:
  scan:
    permissions: { contents: read }
    uses: mikomiel/merge-guard/.github/workflows/reusable-public-content.yml@<40-hex-commit-sha>
    with:
      check-identifiers: true
  dependencies:
    if: github.event_name == 'pull_request'
    permissions: { contents: read }
    uses: mikomiel/merge-guard/.github/workflows/reusable-dependency-review.yml@<40-hex-commit-sha>
```

Dependency review fails at `low` severity by default. It accepts
`fail-on-severity` and never posts a PR comment. The public-content job
verifies the pinned Gitleaks archive and scans the checkout, history,
raw blobs, file names, authors, committers and messages across all fetched
refs and the checked-out commit. It also scans the name, tagger and message
of every fetched tag. A shallow clone fails. All Gitleaks scans
ignore inline suppression comments, use explicit rules outside the checkout
and reject a root `.gitleaksignore` file. A checkout `.gitleaks.toml` cannot
replace the pinned defaults.

`check-identifiers: true` runs the built-in identifier check. Its source is
`scripts/check_estate_identifiers.py`, and the workflow holds a copy of it.
The caller needs no copy, and a new pin brings new rules. The default is
`false`. New rules can find old text, so read the result of a run before you
require the check. The built-in check runs on the same three inputs as
`identifier-script`. It also reads a tracked `.estate-identifiers` file, if
there is one. Its lines can add rules and cannot remove built-in rules. An
unusable line stops the run. A tracked file is public, so keep private names
out of it: check those before the push, with a local file that Git ignores. On
a pull request the file comes from the test merge, so the pull request can
change it.

Use `identifier-script` for extra rules of your own. With both inputs, your
script runs first, and the built-in check runs after it passes. Omit it if
the caller has no local checker. The Python
script runs once without arguments, then with `--stdin` on unfiltered
blobs and again on commit metadata, messages, paths and tag data. Use plain
repository-relative paths without symlinks for both file inputs. The job
copies these controls from the base commit for pull requests and the
pushed commit for pushes. Merge them before enabling a caller. The script
must be standalone and run with the checkout as its working directory.
Review changes to the caller itself, including which controls it selects.

## Your own Gitleaks rules

Pass `blob-config: scripts/blob-scan.toml` under `with` to add rules or a
narrow exception. Supply a reviewed, self-contained Gitleaks configuration.
The `[extend]` table must contain only `useDefault = true`. The job rejects
external configurations and disabled rules.

- Raw blobs: this configuration replaces the default one, so its exceptions
  apply.
- Commit metadata, messages, paths and tag data: the default scan runs as
  always, and a second scan uses this configuration. An exception to a default
  rule has no effect here, because the default scan does not have it.
- The checkout and the history: the default rules only.

Retain the caller's positive and negative scanner controls.

## Go checksums in raw blobs

Raw blobs have no filename. To allow one known public checksum, use an
exception in `blob-config`.

Alternatively, `allow-go-sum-blob-grammar: true` omits Go module
checksum lines with common module paths from the Gitleaks raw blob stream.
It keeps unusual paths such as those containing `~` or consecutive dots in
the scan. The filter only applies
when every recorded path for the blob is a regular, non-executable
`go.sum` file. A historical alias disables the filter. It checks syntax
only. A substituted, well-formed checksum will also match. Leave the filter
off to detect those substitutions. Combining both options fails.

Before migrating required checks, inspect an actual run for the job names
including any caller prefix. Confirm that branch protection and the gate
both require successful checks at the intended head. Keep existing checks
in place until coverage and names are verified.

## Fork scan

GitHub can hold the CI of an outside contributor until you approve it. The fork scan
reads such a pull request before that, as data, and writes the `fork scan` status on
its head: new commits for secrets, dependency changes, and CodeQL for workflow files,
Python and JavaScript. It runs nothing of the pull request. Go and other languages
stay with your own CI. [How it works](trusted-relay.md#fork-scan).

1. Copy [`examples/fork-scan.yml`](../examples/fork-scan.yml) to
   `.github/workflows/fork-scan.yml` and pin a release that has this section.
2. Under `workflow_run`, name a workflow that runs on your pull requests.
3. Merge it: these events use only the file on the default branch. Then start it by hand
   with the number of an open pull request from a fork.

- The four permissions of the example are necessary. Pass no secret.
- Add no `concurrency` to the caller. The called workflow has its own group.
- The scripts come from the commit that you pin, not from your repository.
- The status is information. Do not add it to `required_checks`: pull requests from your
  own branches never get it.
- It needs GitHub.com. GitHub Enterprise Server does not give a called workflow its own
  commit.
