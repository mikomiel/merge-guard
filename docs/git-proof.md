# Proofs from the commits

`merge_guard/git_proof.py` answers two questions from the commits of a local clone. It
reads no forge and writes nothing. No command uses these functions yet: the gate itself
still follows [cli.md](cli.md).

The clone needs the full history of the commits that you name. Settings, attributes,
replace refs and grafts of the clone do not change an answer.

## Is the new head a clean refresh?

An approval is for one exact head. When the base branch moves, a merge of the base branch
into the pull request makes a new head. `is_clean_refresh` says whether that merge is the
only difference, so that the change is still the one that the reviewer read.

You name the base and the head of the review, and the base and the head of now. The answer
is `True` only when all of these are true:

- Each commit that was added after the review is a merge with two parents. The first
  parent is the reviewed head or another of these merges. The second parent is a commit
  of the base branch.
- The new head contains the current base. The current base and the reviewed head both
  contain the base of the review.
- The pull request changes the same paths as before, and each of them has the same mode
  and the same content as before, on the base and on the head.

So the answer is `False` after a rebase, after one more commit, after a conflict that a
person resolved in a reviewed file, and after the base branch changed a reviewed file. It
is also `False` when git cannot tell. `False` means: get a new review.

When the branch was behind at the time of the review, name the commit where it left the
base branch, not the tip of the base branch. GitHub shows the change from that commit.

The answer is about the review only. A new head always needs its own CI run.

## Did the CI run use a base of this pull request?

`run_base_proof` says whether the base commit of a CI run lies between the base that the
forge recorded for the pull request and the tip of the base branch.

| Answer | Meaning |
| --- | --- |
| `proven` | It lies between them, or it is one of them |
| `refused` | It does not |
| `unknown` | The clone cannot prove it: it does not have the tip, or it is shallow |
