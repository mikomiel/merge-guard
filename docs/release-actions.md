# Release actions

These composite actions publish a release from its tag. One person merges the
release pull request, and nothing else is needed: the tag starts the workflow, and
the GitHub Release becomes visible last.

| Action | What it does | What it refuses |
|---|---|---|
| `actions/release-verify` | Checks the tag and gives its `version` | A tag that is not on `main`, does not match the version files, or moved |
| `actions/release-image` | Builds amd64 and arm64 with an SBOM and an attestation, then tags the image | An image that has no attestation or that nobody can pull without an account |
| `actions/release-finalize` | Publishes the draft release of the tag | A moved tag, or a draft that holds files |

Every refusal prints `release_<action>_refused:` and a reason. A refused image gets no
version tag, and a refused release stays a draft. One check can only run after the publication: `not_immutable` means that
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

## Images

Add this job for each image and name it in `needs` of `finalize`:

```yaml
  image:
    needs: verify
    runs-on: ubuntu-24.04
    timeout-minutes: 60
    permissions:
      contents: read
      packages: write
      id-token: write
      attestations: write
    steps:
      - uses: mikomiel/merge-guard/actions/release-image@<sha>
        with:
          image: ghcr.io/owner/name
```

`file` names another Dockerfile, and `target` a build stage. The version tag has no
`v`: `ghcr.io/owner/name:1.2.3`. `latest` moves only for the highest release of
`main`. The action decides that after the build, so a slow or repeated run of an older
release does not move `latest` back.

GitHub creates a new package as private. The first `image` job therefore stops before
it tags the image. Make the package public in its settings, then run the failed jobs
again.

To verify an image:

```bash
gh attestation verify oci://ghcr.io/owner/name:1.2.3 --repo owner/name
```

## Continue a failed release

Run the failed jobs again:

```bash
gh run rerun <run-id> --failed
```

When that run is gone, start a new one on the same tag:

```bash
gh workflow run release.yml --ref v1.2.3
```

A second run does not build a version that the registry already has, and it only checks
a release that is already published. When the code is wrong, release the next version.
Never move a tag.
