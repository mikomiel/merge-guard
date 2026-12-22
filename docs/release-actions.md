# Release actions

These composite actions publish a release from its tag. One person merges the
release pull request, and nothing else is needed: the tag starts the workflow, and
the GitHub Release becomes visible last.

| Action | What it does | What it refuses |
|---|---|---|
| `actions/release-verify` | Checks the tag and gives its `version` | A tag that is not on `main`, does not match the version files, or moved |
| `actions/release-finalize` | Publishes the draft release of the tag | A moved tag, or a draft that holds files |

Every refusal prints `release_<action>_refused:` and a reason, and the release stays
a draft. One check can only run after the publication: `not_immutable` means that
the release is public but can still change. The workflow token cannot read that
setting earlier, so do step 3 first.

## Set up a repository

1. Copy [`.github/workflows/release.yml`](../.github/workflows/release.yml). Replace
   `$/` with `mikomiel/merge-guard/` and pin each action to the 40-hex commit SHA of
   a merge-guard release. Put your own jobs between `verify` and `finalize`, and name
   them in `needs` of `finalize`.
2. Let Release Please create the tag and a draft. Set `draft` and
   `force-tag-creation` to `true` in `release-please-config.json`, and keep
   `include-component-in-tag` at `false`. Give it a personal access token: a tag
   that `GITHUB_TOKEN` creates starts no workflow.
3. Turn on immutable releases in the repository settings. `release-finalize`
   fails when the published release is not immutable.
4. Add a tag ruleset for `refs/tags/v*` that blocks updates and deletions.
5. For Dependabot, add the `github-actions` ecosystem. It updates the pins.

## Continue a failed release

Run the failed jobs again:

```bash
gh run rerun <run-id> --failed
```

When that run is gone, start a new one on the same tag:

```bash
gh workflow run release.yml --ref v1.2.3
```

A second run only checks a release that is already published. When the code is
wrong, release the next version. Never move a tag.
