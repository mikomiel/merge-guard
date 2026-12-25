# merge-guard

merge-guard is a pre-merge gate for GitHub pull requests, for repositories where
agents or people open them. It publishes a `review` status for each head. It merges
a pull request only when the approval and green CI belong to that exact head, the
branch is up to date and every changed path is on your allowlist. A person merges
the rest. Missing evidence is a refusal, and each refusal has a code. The command
line also reads Forgejo, but does not write there
([docs/cli.md](docs/cli.md#forgejo)).

## Use it in a repository

You need admin rights, squash merging allowed, a CI workflow that runs on
`pull_request` and the default branch as your base branch. A private repository
needs a paid GitHub plan for branch protection. For a merge commit instead of a squash,
see [`merge_method`](docs/cli.md#policy-schema).

You also need a reviewer: another person, or a GitHub App that submits approving
reviews. merge-guard does not review. The pull request author never counts as the
reviewer. Another person with write access can turn `review` green, but only the
configured reviewer's approval merges.

### 1. Copy the files

Run this at the root of your repository. It takes the files of the latest release:

```sh
tag=$(gh api repos/mikomiel/merge-guard/releases/latest --jq .tag_name)
sha=$(gh api "repos/mikomiel/merge-guard/commits/$tag" --jq .sha)
echo "$tag $sha"
mkdir -p .github/workflows
get() {
  gh api "repos/mikomiel/merge-guard/contents/examples/$1?ref=$sha" \
    -H "Accept: application/vnd.github.raw" > "$2"
}
get merge-guard.toml .github/merge-guard.toml
get review.yml .github/workflows/merge-guard-review.yml
get review-relay.yml .github/workflows/review-relay.yml
get merge.yml .github/workflows/merge-guard-merge.yml
```

### 2. Fill the policy

Replace every placeholder in `.github/merge-guard.toml`
([all fields](docs/cli.md#policy-schema)).

- `base_branch` in `[repository]` is your default branch. Change `main` if it has
  another name.
- `reviewer_type` is `Bot` for a GitHub App and `User` for a person.
- `required_checks` are the exact names of your CI jobs.
- `ordinary` lists what the gate may merge. Keep workflows and the policy out of it.
- Keep `carry_unchanged_diff = false`. An older release reads an absent key as `true`.

Find `reviewer_id` with one of these commands. An App login ends in `[bot]`, and
the URL needs the brackets encoded.

```sh
gh api users/LOGIN --jq .id
gh api 'users/APP-NAME%5Bbot%5D' --jq .id
```

This command lists the jobs that ran for the head of a pull request. Use a recent
one, and take only jobs that run on every pull request:

```sh
gh api --paginate "repos/OWNER/REPO/commits/refs/pull/NUMBER/head/check-runs?per_page=100" \
  --jq '.check_runs[] | select(.app.slug == "github-actions") | .name' | sort -u
```

### 3. Pin the action

- Replace the 40 zeros in the review and merge workflows with the SHA from step 1.
- In `merge-guard-review.yml`, replace `CI` with the `name:` of your CI workflow.
- In `review-relay.yml`, replace `main` with the same name as `base_branch`.
- In `merge-guard-merge.yml`, the `release` job is commented out. Turn it on only if
  your `.github/workflows/release-please.yml` declares `on: workflow_call`. Without
  that file GitHub rejects the whole workflow.

Keep each `permissions` block: the review workflow writes statuses, the merge
workflow writes contents, pull requests and issues. You need no secret.

**A merge by the gate starts no `on: push` workflow.** The gate merges with the
workflow token, and GitHub starts no `push` run for what that token does. If a
deployment, a release or a check runs on a push to your base branch, call it from
the merge workflow, as the commented `release` job shows
([more](docs/troubleshooting.md#a-workflow-did-not-run-after-a-merge)).

Which file wakes which:

- Your CI and `review-relay.yml` wake `merge-guard-review.yml`.
- `merge-guard-review.yml` wakes `merge-guard-merge.yml`.

Their schedules are only a repair: GitHub can start one hours late on a quiet
repository. Read [docs/trusted-relay.md](docs/trusted-relay.md) before you change a
trigger.

### 4. Merge the files, then protect the branch

A person merges the pull request that adds these files, because the gate runs only
from the default branch. Until you protect the branch, a gate run fails with
`write_refused_outside_trusted_workflow`.

The next command **replaces** the current protection of the branch. Use your
repository and branch, and one `checks` entry for each of `required_checks`. The
number 15368 is GitHub Actions.

```sh
gh api -X PUT repos/OWNER/REPO/branches/main/protection --input - <<'JSON'
{
  "required_status_checks": {
    "strict": true,
    "checks": [
      {"context": "CHECKS", "app_id": 15368},
      {"context": "review", "app_id": 15368}
    ]
  },
  "enforce_admins": true,
  "required_pull_request_reviews": null,
  "restrictions": null
}
JSON
```

To keep other rules, use the repository settings instead: require your checks and
`review`, require up-to-date branches, include administrators, and allow no bypass,
force push or deletion.

To undo this step, or when the gate itself is broken, read
[Switch the gate off](docs/pin-bump.md#switch-the-gate-off).

### 5. Open a test pull request

1. With an account that is not the reviewer, open a pull request that changes only
   `README.md`.
2. `review` is `pending` with `current_head_approval_required`, and GitHub blocks
   the merge.
3. The reviewer approves. `review` turns green, and after green CI the merge run
   squash-merges the pull request.

If it stays open, the summary of the merge run gives the reason. To see every reason, run
this at the root of your repository, with the SHA from step 1 and the number of the pull
request. It needs Python 3.11 or later and a `gh` that is
logged in, and it changes nothing on GitHub:

```sh
git clone https://github.com/mikomiel/merge-guard ../merge-guard
git -C ../merge-guard checkout --detach SHA
python3 ../merge-guard/scripts/merge_guard.py doctor --text
python3 ../merge-guard/scripts/merge_guard.py explain --pr NUMBER --text
```

`doctor` [checks the setup](docs/cli.md#the-setup-check), and `explain` says why the
pull request does not merge. An agent leaves out `--text` and gets JSON.
[docs/reasons.md](docs/reasons.md) gives the next action for each code.

## A new head needs a new approval

An approval counts only for its own head, also when the patch stays the same. The
key `carry_unchanged_diff` changed that in older releases. That rule is removed:
`true` has no effect in this release, and the key is `false` when you leave it out
([docs/cli.md](docs/cli.md#policy-schema)).

## More

- [docs/cli.md](docs/cli.md): the contract. Read it before you build on the gate.
- [docs/reasons.md](docs/reasons.md): each refusal code and the next action.
- [docs/troubleshooting.md](docs/troubleshooting.md): a pull request does not merge.
- [docs/pin-bump.md](docs/pin-bump.md): move a pin to a new release, or switch the
  gate off.
- [docs/classifier-rules.md](docs/classifier-rules.md): rules for
  `scripts/assurance.py`, which classifies a change.
- [docs/ci-evidence.md](docs/ci-evidence.md): judge a CI run from your own program.
- [docs/git-proof.md](docs/git-proof.md): what the commits prove about a pull request.
- [docs/executor-operations.md](docs/executor-operations.md): how a merge executor reaches
  the gate.
- [docs/release-actions.md](docs/release-actions.md): publish a release from a tag.
- [docs/direction.md](docs/direction.md): what is planned.
- [CONTRIBUTING.md](CONTRIBUTING.md): work on merge-guard.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
