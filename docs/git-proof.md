# Proofs from the commits

`merge_guard/git_proof.py` answers two questions from the commits of a local clone. It
reads no forge and writes nothing. No command uses these functions yet: the gate itself
still follows [cli.md](cli.md).

The clone needs the full history of the commits that you name. Settings, attributes,
replace refs and grafts of the clone do not change an answer.

The functions fetch nothing. In a partial clone, a proof that needs a missing object answers
`False`, `refused` or `unknown`. An older git that does not know `GIT_NO_LAZY_FETCH` ignores
it and fetches the object.

## Is the new head a clean refresh?

An approval is for one exact head. When the base branch moves, a merge of the base branch
into the pull request makes a new head. `is_clean_refresh` says whether that merge is the
only difference, so that the change is still the one that the reviewer read.

You name the base and the head of the review, and the base and the head of now. The answer
is `True` only when all of these are true:

- Each commit that was added after the review is a merge with two parents. The first
  parent is the reviewed head or another of these merges. The second parent is a commit
  of the base branch.
- The new head contains the current base.
- The base of the review is the only merge base of the reviewed head and the current base.
- The pull request changes the same paths as before, and each of them has the same mode
  and the same content as before, on the base and on the head.

So the answer is `False` after a rebase, after one more commit, after a conflict that a
person resolved in a reviewed file, and after the base branch changed a reviewed file. It
is also `False` after the base branch merged commits of the pull request that it did not
have at the review, even when it reverted them later. It is `False` in a shallow clone and
when git cannot tell. `False` means: get a new review.

As the base of the review, name the merge base of the reviewed head and the base branch at
the time of the review (`git merge-base <reviewed head> <base>`). GitHub starts the diff of
a pull request there. For a branch that merged the base branch before the review, this is
later than the commit where the branch left the base branch.

The content of a commit between the review and the new head is not compared on its own.
Only the final content is compared, as in a review of a pull request with several commits.

The answer is about the review only. A new head always needs its own CI run.

## Did the CI run use a base of this pull request?

`run_base_proof` says whether the base commit of a CI run was a state of the base branch
from the base that the forge recorded for the pull request up to the tip of the base branch.
The states are the first-parent line of the tip, as `git log --first-parent` shows it. A
commit from inside a merged branch is not on that line.

| Answer | Meaning |
| --- | --- |
| `proven` | The tip contains the recorded base. The run base is the recorded base, or it is on the first-parent line of the tip and contains the recorded base |
| `refused` | The clone does not show this |
| `unknown` | The clone cannot prove it: it does not have the tip, it is shallow, or git does not answer |

An earlier tip that a later push made a second parent is not on the first-parent line. It is
`refused`, unless it is the recorded base. A CI run on the current tip does not have this
limit.
