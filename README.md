# merge-guard

merge-guard is a gate that runs before a merge on GitHub. It merges a pull request only
when the approval and green CI are for its head, the latest commit of the pull request.
It is for repositories where AI agents or people open many pull requests.

The branch must also be up to date and be in your repository, not in a fork, and every
changed path must be on your allowlist. A person merges the rest. The gate publishes a
commit status with the name `review` for each head, and branch protection requires it.
Missing evidence is a refusal, and each refusal has a stable code.

## An example

An agent opens pull request 42 in `octo-org/example-app`. CI is green and the reviewer
approves. Then the agent pushes one more commit, and CI is green again. The approval is
still on the page, but it is for the older commit. At the root of the repository:

```console
$ python3 ../merge-guard/scripts/merge_guard.py explain --pr 42 --text
Pull request 42 at 9b2e4d7a10c5: the gate would not merge it.

1. current_head_approval_required
   Cause: No counted approval is at this head. An approval of an earlier head does not count
   Next: Request a review of this head from the configured reviewer. See troubleshooting (docs/troubleshooting.md#the-gate-says-pending-and-the-review-looks-approved)

2. review_status_not_success
   Cause: The head has no successful gate status
   Next: Run the review workflow and read its verdict

3. mergeability_not_clean (blocked)
   Cause: The forge does not report the pull request as cleanly mergeable: a conflict, a branch behind its base, branch protection, or no answer yet
   Next: Resolve conflicts, update the branch or satisfy the protection rule. If the forge had no answer yet, run again. The decision names the state: see a pull request that is not clean (docs/cli.md#a-pull-request-that-is-not-clean)
```

When the reviewer approves `9b2e4d7a10c5`, the gate can turn the `review` status green and
merge. The `docs/` paths in the output are files of merge-guard.

## Try it in two minutes

```sh
git clone https://github.com/mikomiel/merge-guard
cd merge-guard
python3 scripts/demo.py
```

The demo runs the real gate on made-up GitHub answers. It needs Python 3.11 or newer, and
no account, network access or token after the clone.

## Do you need it?

Maybe not. With branch protection or rulesets, GitHub can require approving reviews and
status checks, require a review from the code owner of a changed file, dismiss stale
approvals when the diff changes, require approval of the most recent push and require an
up-to-date branch. Auto-merge then merges when the required
reviews and checks pass. A merge queue (public repositories of an organization, or private
ones on Enterprise Cloud) handles busy branches. Dismissal of stale approvals already
covers the example above. If that is all you need, use GitHub alone.

merge-guard works on top of branch protection and adds:

- an allowlist of paths that may merge without a person. A code owner rule adds a reviewer
  for a path, but does not keep auto-merge away from it;
- one named reviewer for every path, which can be a GitHub App. Code owners are users or
  teams;
- a stable code and a next step for each refusal, as JSON that an agent can act on;
- one decision about one exact commit: approval, checks and changed paths. A skipped or
  neutral required check is not a pass, although GitHub branch protection accepts it;
- at most one merge in each run.

Do not use it if:

- you have no reviewer: merge-guard does not review, and the author never counts;
- your repository is private and on no paid GitHub plan, so it has no branch protection;
- you need to merge many pull requests quickly;
- you want it to merge on another forge. The command line reads Forgejo but does not write
  to it ([more](docs/cli.md#forgejo)).

## Install it

You need admin rights and a reviewer. The [setup guide](docs/setup.md) has every command.

1. [Copy four files](docs/setup.md#1-copy-the-files) from the latest release into your
   repository.
2. [Fill the policy](docs/setup.md#2-fill-the-policy): the reviewer, the required checks
   and the paths that may merge without a person.
3. [Pin the action](docs/setup.md#3-pin-the-action) to the release commit, and name your
   CI workflow and base branch.
4. [Have a person merge the files, then protect the branch](docs/setup.md#4-merge-the-files-then-protect-the-branch).
   The command there replaces the current protection.
5. [Open a test pull request](docs/setup.md#5-open-a-test-pull-request).

**A merge by the gate starts no `on: push` workflow.** If a deployment or a release runs
on a push to your base branch,
[call it from the merge workflow](docs/troubleshooting.md#a-workflow-did-not-run-after-a-merge).

## Status and limits

merge-guard is a 0.x project with one maintainer, who uses it on their own repositories.
A new release can change the policy file, the command line or the output. A published
refusal code keeps its meaning. Read [docs/pin-bump.md](docs/pin-bump.md) before you move
to a new release.

AI coding agents write most of the code and documents. An independent AI reviewer reviews
each pull request at its exact commit, and CI must be green. The maintainer sets the
direction and decides on every release. Read the code before you give it write access to
your repository.

## Links

- Use it: [setup](docs/setup.md), [command line and policy](docs/cli.md),
  [update a pin or switch it off](docs/pin-bump.md), [examples](examples).
- Something does not work: [troubleshooting](docs/troubleshooting.md),
  [refusal codes](docs/reasons.md), [report a vulnerability](SECURITY.md).
- Build on it: [the contract](docs/cli.md), [classifier rules](docs/classifier-rules.md),
  [CI evidence](docs/ci-evidence.md), [commit proofs](docs/git-proof.md),
  [merge executors](docs/executor-operations.md),
  [reusable workflows](docs/reusable-workflows.md),
  [release actions](docs/release-actions.md), with
  [Go checks and builds](docs/release-actions.md#go-programs).
- Contribute: [CONTRIBUTING.md](CONTRIBUTING.md), [code of conduct](CODE_OF_CONDUCT.md),
  [maintaining and releases](docs/maintaining.md), [direction](docs/direction.md).

## Licence

Apache-2.0. See [LICENSE](LICENSE).
