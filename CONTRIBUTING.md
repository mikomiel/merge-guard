# Contributing

AI agents write much of merge-guard. Your work is welcome, with or without AI tools,
when you understand the change and have run the checks. Please follow the
[code of conduct](CODE_OF_CONDUCT.md).

## Ask or report

- A bug, an idea or a question:
  [open an issue](https://github.com/mikomiel/merge-guard/issues/new/choose).
- A vulnerability: [report it privately](SECURITY.md), never in a public issue.

This repository is public. Use synthetic names such as `octo-org/example-app`. Do not
paste host names, private addresses, ticket numbers, customer names or credentials.

## Pick a task

Look for the label
[good first issue](https://github.com/mikomiel/merge-guard/labels/good%20first%20issue).
You can also choose another open issue, but not one with the label `after-import`: it
waits for code that is not in this repository yet. **Comment on it before you start**, so
that two people do not do the same work. Open an issue before you change behaviour. A bug
fix can go straight to a pull request.

## Set up

You need Git and Python 3.12, the version that CI uses. CI runs on Linux only. These
steps are for Linux and macOS, but macOS is not tested in CI. Native Windows is
untested; try WSL. Debian and Ubuntu can need the package `python3-venv`.

Fork the repository on GitHub. Then replace `YOUR-NAME` with your GitHub login:

```sh
git clone https://github.com/YOUR-NAME/merge-guard
cd merge-guard
git remote add upstream https://github.com/mikomiel/merge-guard
git fetch upstream --tags
git switch --no-track -c my-change upstream/main
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
```

## Run the checks

Commit your change first: the manifest check reads the last commit. If you changed a file
in `merge_guard/`, `scripts/assurance.py`, `scripts/merge_guard.py` or
`scripts/reference-rules.toml`, [refresh the manifest](#the-release-manifest) before you
run the checks. Without that, the manifest check and one test fail.

```sh
python3 scripts/check_estate_identifiers.py
python3 scripts/release_manifest.py check
ruff check .
python -m pytest -q
```

Some tests are skipped when a tool or a service is missing. CI also scans for secrets
with Gitleaks. To run that scan before you push, install Gitleaks 8.30.1
([details](docs/maintaining.md#public-content-checks)):

```bash
bash scripts/scan_public_content.sh
```

### The release manifest

`release-manifest.json` records the files that users copy. The command reads your last
**commit**, not your working files. So commit your change, then run:

```sh
python3 scripts/release_manifest.py write
git commit -m "chore: refresh the release manifest" release-manifest.json
```

Do this again after each later change to those files. A new file in `merge_guard/`
needs a new entry: ask in the issue first.

Another pull request can land first and change the same lines. If GitHub then shows a
conflict in this file, take the version from `main` and refresh it:

```sh
git fetch upstream; git merge upstream/main
git checkout --theirs release-manifest.json
git add release-manifest.json
git commit --no-edit
python3 scripts/release_manifest.py write
git commit -m "chore: refresh the release manifest" release-manifest.json
```

For a conflict in another file, edit that file and `git add` it before the first
`git commit`.

## Open the pull request

Push the branch to your fork:

```sh
git push -u origin my-change
```

Then open your fork on GitHub, choose **Compare & pull request**, and check that the base
is `mikomiel/merge-guard`, branch `main`.

## A good pull request

- One change, with tests and documentation for it.
- A description of what changed, why, and what you ran.
- A title in [Conventional Commits](https://www.conventionalcommits.org/) form. Commits
  are squashed, and the title becomes the commit subject. Use `feat`, `fix`, `perf`,
  `docs`, `test`, `refactor`, `ci` or `chore`, for example:
  - `fix: report an unreadable private rules file as a setup error`
  - `feat(doctor): check the merge method of the policy`
  - `docs: explain how to switch the gate off`
- With only one commit, give the commit the same subject: GitHub can offer it instead
  of the title.
- A branch that is up to date: `git fetch upstream && git merge upstream/main`
- "Allow edits by maintainers" left on.

## What happens to your pull request

1. If this is your first contribution, GitHub holds the workflows until the maintainer
   approves the run.
2. The `review` status stays `pending`. That is normal.
3. The maintainer's side starts a review of your exact commit. An AI reviewer app or
   the maintainer reviews it. The maintainer, or an agent session that works for the
   maintainer, reads the change. An approval from a passer-by does not count.
4. A new commit needs a new CI run and a new review.
5. The maintainer merges a pull request from a fork, also when it changes only
   documents (`README.md`, `CHANGELOG.md`, `docs/**`). The gate never merges it.

You do not merge your own pull request. Only the maintainer merges a release. There is
one maintainer, who works on this in spare time, so expect an answer in a few days.

## Licence

Contributions are accepted under the Apache-2.0 licence; inbound equals outbound.
