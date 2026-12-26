# Install merge-guard in a repository

This is the full guide. For what merge-guard is and when you do not need it, read the
[README](../README.md). The commands use `OWNER/REPO` and `NUMBER` as placeholders.

## Before you start

You need:

- admin rights on the repository;
- squash merging allowed (for a merge commit instead, see
  [`merge_method`](cli.md#policy-schema));
- a CI workflow that runs on `pull_request`;
- the default branch as the base branch of your pull requests;
- a paid GitHub plan, if the repository is private, for branch protection;
- a reviewer: another person, or a GitHub App that submits approving reviews;
- `gh`, logged in. For the checks in step 5 also `git` and Python 3.11 or newer.

merge-guard does not review. The pull request author never counts as the reviewer.
Another person with write access can turn `review` green, but only the configured
reviewer's approval merges.

## 1. Copy the files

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

## 2. Fill the policy

Replace every placeholder in `.github/merge-guard.toml`
([all fields](cli.md#policy-schema)).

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

### A new head needs a new approval

An approval counts only for its own head, also when the patch stays the same. The
key `carry_unchanged_diff` changed that in older releases. That rule is removed:
`true` has no effect in this release, and the key is `false` when you leave it out
([docs/cli.md](cli.md#policy-schema)).

## 3. Pin the action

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
([more](troubleshooting.md#a-workflow-did-not-run-after-a-merge)).

Which file wakes which:

- Your CI and `review-relay.yml` wake `merge-guard-review.yml`.
- `merge-guard-review.yml` wakes `merge-guard-merge.yml`.

Their schedules are only a repair: GitHub can start one hours late on a quiet
repository. Read [docs/trusted-relay.md](trusted-relay.md) before you change a
trigger.

## 4. Merge the files, then protect the branch

A person merges the pull request that adds these files, because the gate runs only
from the default branch. Until you protect the branch, a gate run fails with
`write_refused_outside_trusted_workflow`.

The second command below **replaces** the current protection of the branch. To keep a
record of the old settings, run this first. If GitHub answers 404, there was no classic
protection, and you can delete the file:

```sh
gh api repos/OWNER/REPO/branches/main/protection > ../protection-before.json
```

Then set the new protection. Use your repository and branch, and one `checks` entry for each of
`required_checks`. The number 15368 is GitHub Actions.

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
force push or deletion. GitHub may not offer `review` there yet, because a required check
must have succeeded in the repository in the past seven days. In that case:

1. Protect the branch with your CI checks only. Until `review` is required too, GitHub does
   not block a merge without it.
2. Open the test pull request of step 5 and let the reviewer approve it.
3. When `review` is green, add it as a required check with GitHub Actions as its source.

To undo this step, or when the gate itself is broken, see
[How to undo](#how-to-undo).

## 5. Open a test pull request

1. With an account that is not the reviewer, open a pull request that changes only
   `README.md`. Its branch must be in this repository: the gate never merges a pull
   request from a fork.
2. `review` is `pending` with `current_head_approval_required`, and GitHub blocks
   the merge.
3. The reviewer approves. `review` turns green, and after green CI the merge run
   squash-merges the pull request.

If it stays open, the summary of the merge run gives the reason. To see every reason, run
this at the root of your repository, with the SHA from step 1 and the number of the pull
request. It needs Python 3.11 or later and a `gh` that is logged in, and it changes
nothing on GitHub:

```sh
git clone https://github.com/mikomiel/merge-guard ../merge-guard
git -C ../merge-guard checkout --detach SHA
python3 ../merge-guard/scripts/merge_guard.py doctor --text
python3 ../merge-guard/scripts/merge_guard.py explain --pr NUMBER --text
```

`doctor` [checks the setup](cli.md#the-setup-check), and `explain` says why the
pull request does not merge. An agent leaves out `--text` and gets JSON.
[docs/reasons.md](reasons.md) gives the next action for each code.

## How to undo

Also use this when the gate itself is broken. While the branch requires the status
`review`, nothing merges without the gate, and deleting its workflows does not change
that.

**After the first command below no approval is needed.** With the protection from step 4,
only your other required checks still protect the branch: anyone with write access can
merge a green pull request, on every path. If no required check is left, they can also
push straight to the branch. To keep a review, first turn on "Require a pull request
before merging" with at least one approval, and dismiss stale approvals.

1. Remove the required status of the gate. Use your branch and status name if they are
   not `main` and `review`:

   ```sh
   gh api -X DELETE \
     repos/OWNER/REPO/branches/main/protection/required_status_checks/contexts \
     -f 'contexts[]=review'
   ```

   This does not bring back the protection that step 4 of the setup replaced. Set the old
   rules again in the repository settings, with `../protection-before.json` as your record.
   GitHub does not accept that file as it is.

2. Stop the workflows. If the merge workflow calls a release or a deployment, give that
   workflow another trigger first:

   ```sh
   gh workflow disable merge-guard-merge.yml -R OWNER/REPO
   gh workflow disable merge-guard-review.yml -R OWNER/REPO
   ```

3. To remove the gate for good, delete these four files in one pull request:
   `.github/workflows/merge-guard-merge.yml`, `.github/workflows/merge-guard-review.yml`,
   `.github/workflows/review-relay.yml` and `.github/merge-guard.toml`.

[Switch the gate off](pin-bump.md#switch-the-gate-off) covers rulesets, other file names
and how to switch the gate on again.
