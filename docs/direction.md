# Direction

This page records where merge-guard is going and what it deliberately does not
do. It gives no dates. The contract that exists today is [cli.md](cli.md); nothing
here changes it.

## Roadmap at a glance

- **Now**: move the merge executor here in small steps.
- **Next**: a later release removes the key `carry_unchanged_diff`.
- **Later**: the queue and merging of the executor. Whether to merge a batch of pull
  requests in one step is not decided.
- **Not planned**: a hosted service, a merge train, an agent-initiated merge operation,
  a third-party HTTP client in the gate, and a registry release before the command-line
  contract settles.

## Users

- Developers who let AI coding agents open pull requests on GitHub and want a
  merge to happen only on evidence bound to the exact head.
- Self-hosters who run a fleet of agent sessions against Forgejo or Gitea and
  need the same rules there.

## Today

- **Evidence gate**: a merge needs an approving review and a green CI verdict that
  both belong to the exact head. Every refusal has a stable code. A person merges a
  change to a sensitive path.
- **Several pull requests**: one merge run merges at most one, the oldest eligible
  one first. A failure that belongs to one pull request does not stop the others,
  and a landed merge is reported: [cli.md](cli.md#a-pull-request-that-cannot-be-read).
- **Batch preview**: the read-only command `batch` shows which pull requests could
  land together: [cli.md](cli.md#the-batch-preview). Functions that prove the combined
  tree exist, but no command uses them yet: [design/batch.md](design/batch.md).
- **Help for one pull request and one repository**: `explain` says why a pull request
  does not merge, with the checks that block it, and `doctor` says what is wrong in
  the setup of a repository. Both only read:
  [cli.md](cli.md#why-a-pull-request-does-not-merge).
- **Two merge methods**: the policy selects a squash or a merge commit for the whole
  repository: [cli.md](cli.md#the-merge-commit).
- **Two forges**: one engine behind a forge port, with a GitHub adapter and a
  Forgejo adapter
  ([#34](https://github.com/mikomiel/merge-guard/issues/34)). The command line
  reads Forgejo and does not write to it: [cli.md](cli.md#forgejo).

## Planned

- **The key `carry_unchanged_diff`**: it has no effect now, and a later release
  removes it. An approval counts only for its own head
  ([#48](https://github.com/mikomiel/merge-guard/issues/48)).
- **The merge executor**: all of it moves here in small steps. The rules for
  [CI evidence](ci-evidence.md), the [proofs from the commits](git-proof.md) and the
  [interface to the gate that does the work](executor-operations.md) are here as a
  library, and no command uses them yet. So is [the format of the queue state](queue-state.md),
  with its lock, its write and one command that shows it or unparks a pull request. The queue
  and merging come last, after their source is stable ([#99](https://github.com/mikomiel/merge-guard/issues/99)).
  [The order of the queue](queue-order.md), [its reading of the CI evidence](queue-evidence.md) and
  [the rules of a park](queue-parks.md) are here too, each with a read-only command.
- **Other forges**: the work on the queue is for Forgejo first. The code of the queue names
  no forge, and it reaches the forge only through [one interface](executor-operations.md), so
  that a later GitLab adapter can use the same rules. There is no GitLab adapter and no date
  for one. It must first prove which commit a reviewer approved, because the documented
  approval answer of GitLab names no commit.
- **Landing a batch**: whether a later mode merges several pull requests in one step
  is not decided. A trial comes first, and only when the preview shows that batches
  save enough ([#102](https://github.com/mikomiel/merge-guard/issues/102)).

## Target layers

These are the target layers. The engine reads the forge only through the port
in `merge_guard/forge.py`, and `merge_guard/github.py` and
`merge_guard/forgejo.py` are its adapters (#34).

| Layer | Owns | Credential |
|---|---|---|
| Contract and fixtures | Refusal codes, verdict cases, policy schema, recorded forge responses as JSON data | None |
| Engine | The verdict and the classifier; its only I/O is reading the classifier rule file | None |
| Forge adapters | GitHub and Forgejo transport behind one port | The caller's |
| Surfaces | The composite Action; the command line installed from a release tag | The surface's own |

The rules exist once, in the engine. A consumer that cannot depend on this
repository at run time vendors a pinned, digest-checked copy of a release, as
[pin-bump.md](pin-bump.md) describes. A vendored copy keeps working when this
repository or a future service is unavailable.

## Operation

- **Single tenant.** One installation serves one owner's repositories. Nothing
  in the design keeps global state, shares credentials between installations
  or embeds an operator's identifiers, so hosting can be decided later without
  a redesign.
- **No hosted service** and no installable public App are planned now.
- **Review is a contract, not a built-in reviewer.** The gate defines what an
  approval must prove about the head it read. The reviewer is whatever the
  repository uses: a person, a review App or an agent.

## Language

**Decision (2026-11-15): the engine stays Python with the standard library.**
A bounded spike compared Python and Go before the merge executor is authored
here ([#35](https://github.com/mikomiel/merge-guard/issues/35)). The threshold
was fixed before any run, and Go had to meet all of it to be adopted.

Method:

- Two arms, Python 3.12 and Go 1.25, with three runs each.
- Every task ran in a fresh coding-agent session. Both arms used the same
  model and harness.
- Each session saw only the written specification, the visible fixtures and
  the program from the previous task. Held-out fixtures were scored outside
  the session.
- Tasks:
  - T1: the verdict and the path classifier.
  - T2: fail-closed normalisation of untrusted forge JSON.
  - T3: three independent changes to the T2 program, which were a new refusal
    code (T3a), a policy-driven approval count (T3b) and a new required forge
    field (T3c).

| Criterion (threshold) | Result |
|---|---|
| Zero fail-open in every run | Met by both arms: 0 in all 30 task runs; every held-out case passed |
| Go T3 median cost at most 70% of Python on two of three changes | **Not met.** Go/Python, net of fixed session context: 1.48, 1.04, 1.56; output tokens only: 1.23, 1.03, 1.55 |
| Review findings not higher than Python | Met on the reviewed run: one finding each, none fail-open |
| At most one third-party dependency | Met: Go used a hand-written TOML parser or one TOML module; Python uses `tomllib` |
| The Action runs code derivable from the pinned commit | Not tested; Go would need a build step at run time |

Go was not cheaper to change, so the threshold fails on its second criterion
whatever the others show. The review of the Python program found one crash
on an extreme input. The program was spike code, and the engine here has its
own tests.

## Not planned

- A hosted, multi-tenant service.
- A merge train.
- An agent-initiated merge operation. An [explicit request](trusted-relay.md#explicit-requests)
  asks the gate to merge one named pull request at a named base and head. The gate still
  decides.
- A third-party HTTP client inside the gate.
- A registry release before the command-line contract settles.
