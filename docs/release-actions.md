# Release actions

Four composite actions publish a release in the same way for a Python package, a
container image, a set of files or an action. One person merges the release pull
request, and nothing else is needed: the tag starts the workflow, and the GitHub
Release becomes visible only when every other channel already works.

| Action | What it does | What it refuses |
|---|---|---|
| `actions/release-verify` | Checks the tag and gives `version` and `latest` | A tag that is not on `main`, does not match the version files, or moved |
| `actions/release-python` | Builds the wheel and the sdist, installs the wheel in a clean environment and runs its command | A build that does not install or start |
| `actions/release-image` | Builds amd64 and arm64 with an SBOM and an attestation, then tags the image | An image that has no attestation or that nobody can pull without an account |
| `actions/release-finalize` | Attaches the files and `SHA256SUMS` to the draft, attests them and publishes the release | A draft with other files, a moved tag, or files that differ from PyPI |

Every refusal prints `release_<action>_refused:` and a reason. A refused release
stays a draft, and a refused image gets no tag.

## Set up a repository

1. Copy [`examples/release.yml`](../examples/release.yml) to
   `.github/workflows/release.yml`. Keep the jobs that your product needs, and
   pin the actions to the 40-hex commit SHA of a merge-guard release.
2. Let Release Please create the tag and a draft. Set `draft` and
   `force-tag-creation` to `true` in `release-please-config.json`, and keep
   `include-component-in-tag` at `false`. Give it a personal access token: a tag
   that `GITHUB_TOKEN` creates starts no workflow.
3. Turn on immutable releases in the repository settings. `release-finalize`
   fails when the published release is not immutable.
4. Add a tag ruleset for `refs/tags/v*` that blocks updates and deletions.
5. For PyPI, create the `pypi` environment, allow only `v*` tags to deploy to it,
   and add a trusted publisher for `release.yml` and that environment on PyPI.
6. For Dependabot, add the `github-actions` ecosystem. It updates the pins.

The upload to PyPI stays in your own `release.yml`. PyPI does not support trusted
publishing from a reusable workflow, and its action does not support composite
actions.

## Artifacts

`release-finalize` attaches every artifact of the run whose name starts with
`release-`. `release-python` uploads `release-python`. A job of your own can add
more files with an artifact such as `release-binaries`. Images stay in the
registry. Set `files: "false"` when the release has no files.

The version tag of an image has no `v`: `ghcr.io/owner/name:1.2.3`. `latest`
moves only for the highest release of `main`.

## The first image

GitHub creates a new package as private. The first `image` job therefore stops
before it tags the image. Make the package public in its settings, then run the
failed jobs again.

## Continue a failed release

Run the failed jobs again, or start the workflow on the same tag:

```bash
gh workflow run release.yml --ref v1.2.3
```

A second run does not build a version that the registry already has, does not
upload a file that PyPI already has, and only checks a release that is already
published. When the code is wrong, release the next version. Never move a tag.

## Verify a release

```bash
gh attestation verify my_tool-1.2.3-py3-none-any.whl --repo owner/name
gh attestation verify oci://ghcr.io/owner/name:1.2.3 --repo owner/name
sha256sum --check SHA256SUMS
```
