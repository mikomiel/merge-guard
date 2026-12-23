# Release actions

Four composite actions publish a release in the same way for a Python package, a
container image, a set of files or an action. One person merges the release pull
request, and nothing else is needed: the tag starts the workflow, and the GitHub
Release becomes visible only when every other channel already works.

| Action | What it does | What it refuses |
|---|---|---|
| `actions/release-verify` | Checks the tag and gives its `version` | A tag that is not on `main`, does not match the version files, or moved |
| `actions/release-python` | Builds and uploads the wheel and the sdist, then installs the wheel in a clean environment and runs its command | A build that does not install or start |
| `actions/release-image` | Builds amd64 and arm64 with an SBOM and an attestation, then tags the image | An image that has no attestation or that nobody can pull without an account |
| `actions/release-finalize` | Replaces the files of the draft with the files of this run and `SHA256SUMS`, attests them and publishes the release | Two files with one name, a moved tag, files that differ from PyPI, or a published release with other files |

Every refusal prints `release_<action>_refused:` and a reason. A refused image gets no
version tag, and a refused release stays a draft. One check can only run after the
publication: `not_immutable` means that the release is public but can still change.
The workflow token cannot read that setting earlier, so do step 3 first.

To move these pins to a newer release, read
[Updating the action](pin-bump.md#updating-the-action).

## Set up a repository

1. Copy [`examples/release.yml`](../examples/release.yml) to
   `.github/workflows/release.yml`. Keep the jobs that your product needs, remove the
   others from every `needs`, and pin the actions to the 40-hex commit SHA of a
   merge-guard release. Without a `pypi` job, remove `pypi-project`. Without any
   files, set `files: "false"`. Every value other than `true` and `false` is refused.
2. Let Release Please create the tag and a draft. Set `draft` and
   `force-tag-creation` to `true` in `release-please-config.json`, and keep
   `include-component-in-tag` at `false`. Give it a personal access token: a tag
   that `GITHUB_TOKEN` creates starts no workflow. The default branch must be `main`.
3. Turn on immutable releases in the repository settings. `release-finalize`
   fails when the published release is not immutable.
4. Add a tag ruleset for `refs/tags/v*` that blocks updates and deletions.
5. For PyPI, create the `pypi` environment, allow only `v*` tags to deploy to it, and
   add a trusted publisher for `release.yml` and that environment on PyPI.
6. For Dependabot, add the `github-actions` ecosystem. It updates the pins.

The upload to PyPI stays in your own `release.yml`. PyPI does not support trusted
publishing from a reusable workflow, and its action does not support composite
actions.

## Files

`release-finalize` attaches every artifact of the run whose name starts with
`release-`. `release-python` uploads `release-python`. A job of your own can add more
files with an artifact such as `release-binaries`. The artifact holds files without
folders and no `SHA256SUMS`. Each file name is used once across all these artifacts:
two files with one name stop the release with `file_duplicate` before anything is
attached. A build matrix therefore puts the platform into the file name, not only into
the artifact name. Name the job in `needs` of `finalize`: without that, the
release can become public before the files exist. Images stay in the registry.

With `pypi-project`, PyPI must already serve exactly the files of that project from this
run: every wheel, and the sdist if the run has one. A missing wheel, one more file or
other bytes stop the release with `pypi_mismatch`. `release-python` builds one wheel and
one sdist. For a wheel for each platform, or for a release without an sdist, build the
wheels in a job of your own and upload them as `release-*` artifacts. The `pypi` job of
the example downloads only `release-python`. Let it download every artifact that has a
wheel or an sdist, each straight into `dist/`: the upload does not look in subfolders.
Name your job in its `needs`.

`release-python` uploads its artifact before it installs the wheel, so the installed
code cannot change the files. The artifact therefore also exists when that check fails.
Every job that publishes the files must name the `python` job in `needs`, directly or
through another job, and must not run after a failure (`if: always()`).

To verify the files of a release:

```bash
sha256sum --check --ignore-missing SHA256SUMS
gh attestation verify my_tool-1.2.3-py3-none-any.whl --repo owner/name
```

## Images

`file` names another Dockerfile, and `target` a build stage. The version tag has no
`v`: `ghcr.io/owner/name:1.2.3`. `latest` moves only for the highest release of
`main`. The action decides that after the build, so a slow or repeated run of an older
release does not move `latest` back.

The action does not move a version tag. Before it writes the tags, it asks the registry
what the version tag names. It refuses when the tag names another image, or when the
registry cannot say. One gap stays, because the question and the write are two requests:
when another client sets the tag between them, the action replaces that tag.

GitHub creates a new package as private. The first `image` job therefore stops before
it tags the image. Make the package public in its settings, then run the failed jobs
again.

To verify an image:

```bash
gh attestation verify oci://ghcr.io/owner/name:1.2.3 --repo owner/name
```

## Continue a failed release

Merge no change of `.github/workflows` between the release pull request and the public
release. GitHub can then refuse the tag or the draft, with HTTP 404, to a token that
has no `workflows` permission.

Run the failed jobs again. This keeps the files that the run already built:

```bash
gh run rerun <run-id> --failed
```

When that run is gone, start a new one on the same tag:

```bash
gh workflow run release.yml --ref v1.2.3
```

A second run does not build an image that the registry already has, does not upload a
file that PyPI already has, and only checks a release that is already published.

A new run builds the files again, so it can finish only when the build gives the same
bytes. `release-python` sets `SOURCE_DATE_EPOCH` to the time of the commit; pin the
build backend in `pyproject.toml` to one version, for example `hatchling==1.33.0`.
Bytes that differ from PyPI are refused with `pypi_mismatch`, and bytes that differ
from a published release with `assets_mismatch`. When the code is wrong, release the
next version. Never move a tag.

### The release-please job failed

- The tag has no draft release: run that job again. It keeps the tag and creates the
  draft. Then run the failed jobs of the `release` run again.
- The draft exists: do not run the job again, because it can create a second draft. On
  the merged release pull request, replace the label `autorelease: pending` with
  `autorelease: tagged`.
- The tag has two drafts: delete one and replace the label in the same way. Then run the
  failed jobs of the `release` run again.
