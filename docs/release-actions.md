# Release actions

Four composite actions publish a release in the same way for a Python package, a
container image, a set of files or an action. Two more actions [check and build Go
programs](#go-programs). One person merges the release pull
request, and nothing else is needed: the tag starts the workflow, and the GitHub
Release becomes visible only when every other channel already works.

| Action | What it does | What it refuses |
|---|---|---|
| `actions/release-verify` | Checks the tag and gives its `version` | A tag that is not on `main`, does not match the version files, or moved |
| `actions/release-python` | Builds and uploads the wheel and the sdist, then installs the wheel in a clean environment and runs its command | A build that does not install or start |
| `actions/release-go` | Builds static Go programs and archives each with the licences of what it links | A version that it cannot prove, a module without a licence, or an output inside the checkout |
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

## Go programs

`actions/go-check` and `actions/release-go` need `go` on the runner: run `actions/setup-go`
first, with Go 1.24 or later. They do not install Go, attest, upload or publish. They ignore
a `go.work` file, so both see the dependencies of `go.mod`. The `go` job of
[`examples/release.yml`](../examples/release.yml) shows both:

```yaml
  go:
    needs: verify
    runs-on: ubuntu-24.04
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1
        with:
          ref: ${{ github.sha }}
          fetch-depth: 0  # Go reads the version from the tag
          persist-credentials: false
      - uses: actions/setup-go@d8cbb8045d7f43706b9177cceb36c1f91a6644d5  # v7.1.0
        with:
          go-version-file: go.mod
          cache: false
      - uses: mikomiel/merge-guard/actions/release-go@<commit SHA>
        with:
          version: ${{ needs.verify.outputs.version }}
          packages: ./cmd/my-tool
          targets: |
            linux/amd64
            windows/amd64
          output: ${{ runner.temp }}/release-go
      - uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9  # v7.0.2
        with:
          name: release-go
          path: ${{ runner.temp }}/release-go/*.tar.gz
          if-no-files-found: error
```

The `verify` job must give its version to this job:

```yaml
  verify:
    outputs:
      version: ${{ steps.verify.outputs.version }}
    steps:
      - id: verify
        uses: mikomiel/merge-guard/actions/release-verify@<commit SHA>
```

Name the `go` job in `needs` of `finalize`.

### `release-go`

| Input | Meaning |
|---|---|
| `version` | Required. `X.Y.Z` without `v` |
| `packages` | Required. Main packages, one per line: `.` or `./cmd/tool` |
| `targets` | Required. `GOOS/GOARCH`, one per line |
| `output` | Required. A directory outside the checkout |
| `working-directory` | The module, default `.` |
| `version-variable` | The string variable that gets the version, for example `main.version` |

For each package and target, `output` gets `<name>_<version>_<os>_<arch>/` and the same
tree as `.tar.gz`. It holds the program and `licenses/`: the `LICENSE` of the repository,
and the licence and notice files of the Go library (`licenses/go/`) and of each linked
module (`licenses/<module path>/`). A licence file has a usual name, such as `LICENSE`,
`LICENSE-MIT`, `LICENCE.txt` or `COPYING.LESSER`; a source file such as `license.go` does not
count. `<name>` is the last part of the import path, as with
`go install`. The same commit gives the same bytes with the same Go, Python and zlib, as on
one runner image.

Without `version-variable`, each program must record `v<version>` of an unmodified
checkout. A tag `vX.Y.Z` does not version a module in a subdirectory, so name a variable
there. The action then checks, without running the program, that the linker set the
variable. A variable with a computed initial value, or one that the program assigns while
it runs, is not detected. Use a target that `go tool nm` can read; it cannot read
WebAssembly.

### `go-check`

It runs `go mod tidy -diff`, `go mod verify`, `gofmt`, `go vet`, `go test -race -shuffle=on`,
then `go vet` and `go build` for each target, then the fuzz tests. It stops at the first
failure with `go_check_refused:`.

| Input | Meaning |
|---|---|
| `working-directory` | The module, default `.` |
| `targets` | Cross-build targets, `GOOS/GOARCH`, one per line |
| `test-timeout` | Default `120s` |
| `fuzz` | Lines of `<package> <FuzzName>` |
| `fuzz-time` | Time for each line of `fuzz`, default `10s` |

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
