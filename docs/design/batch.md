# Landing several pull requests as one batch

**Status:** Proposed. The functions in `merge_guard/batch.py` calculate a batch, and
the read-only mode [`batch`](../cli.md#the-batch-preview) shows it. Nothing writes.

**Issue:** #102.

## The problem

When a branch must be [up to date before a
merge](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches#require-status-checks-before-merging),
each merge makes every other approved pull request stale. A stale one needs a
base update and a new CI run, and a new review when `carry_unchanged_diff` is
off, as in this repository. This is one *round*.

| Ready pull requests | Rounds, updated only when its turn comes | Rounds, all updated after each merge | Rounds for one batch |
| --- | --- | --- | --- |
| 2 | 1 | 1 | 1 |
| 4 | 3 | 6 | 1 |
| 8 | 7 | 28 | 1 |

The last column is the best case: a single head stands for the whole batch, as in
a staging pull request. A stack needs one round for each member with a new head,
but those rounds can run at the same time. For two pull requests a batch saves
nothing.

How often a batch is possible is not known. One sample, this repository on
2026-12-22, by changed paths only, without a check of review or CI: of eight open
pull requests, all eight changed a path that only a person may approve, so the
batch was empty. Without that rule four could go together. The other four shared
a file with an older one, and for one of them the only shared file was the
generated `release-manifest.json`.

## The rules

`plan` takes the open pull requests and a maximum size.

- Oldest first, by number. The input order has no effect.
- A pull request that the gate refuses stays out, with the gate's own code. The
  gate refuses one that is behind the base (`head_is_behind_base`), so the caller
  of `plan` decides about stale ones. The preview counts a pull request that
  needs only a base update as ready, because that is the round a batch saves.
- Two members never change the same path. A rename counts with both names, and
  a file never goes together with a path below a folder of the same name.
- A sensitive change stays out (`batch_sensitive`): a person decides on it
  alone. An unknown or cut-off file list also stays out (`batch_paths_unknown`).
- Two pull requests with one head both stay out (`batch_head_shared`).
- A batch has two members or more. A single one is an ordinary merge
  (`batch_alone`), even when younger ones that share a path with it could go
  together. They get their turn after it lands.

Separate files do not prove that changes work together: one member can call a
function that another one removes. Only CI on the combined tree shows that.

`combine` merges the members one after the other on the base and returns the
tree. `verify` calculates it again and refuses another tree. After a red CI run,
`split` gives two halves to try separately.

Only the commits may decide the tree. The merges therefore run in an empty
scratch repository that reads the objects of the clone and is then deleted:

- Configuration, uncommitted attributes, replace refs and grafts of the clone
  have no effect. Attributes that are committed count, as in a real merge. A
  merge driver that needs configuration does not run.
- A shallow clone is refused (`batch_clone_shallow`). It can hide the merge base,
  and git then loses a change without a conflict. In a partial clone, a file that
  git must read and that is missing gives `batch_git_failed`; nothing is fetched.
- It needs git 2.41 or later, for
  [`--attr-source`](https://github.com/git/git/blob/master/Documentation/RelNotes/2.41.0.adoc).
  Tests ran with 2.47.3 only.

In the layers of [direction.md](../direction.md), `plan` and `split` belong to
the engine and do no I/O. `combine` and `verify` run local git. They are a
separate part next to the forge adapters, and `plan` never calls them.

## What "exact head" means for a batch

A merge stays bound to a review and to CI of the exact head. Approvals of the
members only select them for the plan. They are not evidence for a commit that
did not exist when they were given.

- **Staging pull request:** the exact head is the head of the staging pull
  request. The review and CI name that commit. `verify` ties its tree to the
  base and to the member heads.
- **Stack:** each member keeps its own exact head, and each of them needs its
  own review and CI. One merge request lands them all, so the gate must check
  every head, not only the one in the request.

## Two ways to land a batch

**Staging:** a new branch from the base with one merge commit for each member,
and one pull request for it. **Stack:** GitHub's [stacked pull
requests](https://docs.github.com/en/pull-requests/reference/stacked-pull-requests),
where each member targets the branch of the member below it.

| | Staging pull request | Stack |
| --- | --- | --- |
| CI and review again | Once, for the combined change. The reviewer reads all members in one diff. | Once for each member that gets a new head. The history must be [linear](https://docs.github.com/en/pull-requests/reference/stacked-pull-requests#linear-history), so independent members must be rebased onto each other, which [force-pushes](https://docs.github.com/en/pull-requests/how-tos/create-pull-requests/managing-stacked-pull-requests#rebasing-from-the-github-website) their branches. The runs can go at the same time. GitHub [keeps approvals](https://docs.github.com/en/pull-requests/reference/stacked-pull-requests#rebasing) after a rebase with an unchanged diff. That does not satisfy a gate that requires the exact head. |
| Member pull requests | GitHub marks one as merged when its commits [become reachable](https://docs.github.com/en/pull-requests/reference/pull-request-merges#indirect-merges) from the base. A squash or rebase merge creates new commits, so the members then stay open and something must close them. | Each one merges as itself, with its own [squash or merge commit](https://docs.github.com/en/pull-requests/reference/stacked-pull-requests#merge-methods). |
| Linked issues | A [keyword](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue) works in the staging description or in a commit message. The keywords of the members must be copied. | Each member keeps its description. Keywords count only for a pull request that targets the default branch, and the upper members target another branch. Trial. |
| Permission | `contents: write` for the branch and the merge, `pull-requests: write` to open it. With `GITHUB_TOKEN` its CI [waits for a person](https://docs.github.com/en/actions/concepts/security/github_token#when-github_token-triggers-workflow-runs); a GitHub App token avoids that. | `pull-requests: write` to [create the stack](https://docs.github.com/en/rest/pulls/stacks), `contents: write` to merge and to push the rebased branches. Pushes need the same App token. |
| Repository setting | Merge commits allowed, if members must become merged without another write. That excludes a required linear history. | None found in the documentation. All branches must be [in the same repository](https://docs.github.com/en/pull-requests/reference/stacked-pull-requests), so a pull request from a fork cannot join. |
| Change in merge-guard | Create and clean up the staging branch and pull request. Both forge adapters use the one `merge_method` of the policy, `squash` by default. So staging needs `merge` for the whole repository, or a separate write that closes the members. | The [asynchronous merge](https://docs.github.com/en/rest/pulls/pulls#merge-a-pull-request-asynchronously). The endpoint used today cannot merge a stack. Its `sha` names only one head. |
| How it fails | One bad member makes the whole batch red. `split` costs two more rounds. A new base or member head makes the staging head stale. | The lowest red member blocks all above it; those below can land. A new base breaks the linear history: rebase all, then a round for each. The merge is [all or nothing](https://docs.github.com/en/pull-requests/reference/stacked-pull-requests-apis-and-webhooks). |
| Go back before the merge | Close the staging pull request and delete its branch. The members did not change. | [Unstack](https://docs.github.com/en/rest/pulls/stacks). Each pull request [keeps its current base branch](https://docs.github.com/en/pull-requests/how-tos/create-pull-requests/managing-stacked-pull-requests#unstacking-from-the-github-website) and its rebased commits, so each one needs a repair. |
| Go back after the merge | [Revert](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/reverting-a-pull-request) the staging pull request, which removes every member. Only after a merge commit can one member be reverted by hand; a squash leaves one commit for all. | Revert one member through its own pull request. |

Forgejo is outside this comparison. A staging pull request uses only operations
that both forges have; stacks are a GitHub function.

## What only a trial can answer

1. How often are two or more pull requests ready at the same time, and how many
   of them does each rule keep out? The preview command counts this.
2. Staging: does an indirect merge close the issues that a member links?
3. Staging: can a reviewer judge several unrelated changes in one diff as well
   as one by one?
4. Stack: which linked issues close, and when?
5. Stack: does the merge stop when a lower member gets a new head after the
   gate has read it? The documentation describes the `sha` check only for the
   pull request in the request.
6. Stack: does `Reviewed-Head` stay correct through GitHub's own rebases?
7. Both: does the tree that lands equal the tree from `combine`?

This note recommends neither way. That needs the numbers from question 1 and a
trial of both in a test repository.
