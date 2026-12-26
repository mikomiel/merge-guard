# Reason codes

Every code with which merge-guard says no, its cause and your next action. Search
this page for the code. A test fails when the source has a code that no row names.
[The output](cli.md#output) describes the JSON of a run and its fields, for
example `merge_error` and `merge_unproven`.
The `AUTOMERGE_` codes of the queue state are in [queue-state.md](queue-state.md#error-codes).

## Where a code appears

| Place | What you see |
| --- | --- |
| Status | The description of the `review` status, and `result.heads` of a `status` or `review` run |
| Decision | `reason` of a pull request in the output of a `merge` or `batch` run, and each blocker of `explain`, which gives in `state` the word after `pull_not_ready: ` or after the code of a check. A review verdict other than success is also the reason there |
| Refusal | `merge_guard_refused: <code>` on stderr, and `error` in the JSON output. Exit 1 is a failed operation, exit 2 is an unusable input |

A refusal of a failed request has a second line, `merge_guard_detail:`, with the
[detail of the failure](cli.md#detail-of-a-failed-request). The last line,
`merge_guard_next:`, is the next action from this page.

Text after `: ` is a detail, for example the name of a check. In the tables,
`github_` and `forgejo_` name the forge of the run.

A run that exits 0 can still carry a negative verdict. Read the code, not the
exit status.

## Review verdict

A status `success` is not in this table.

| Code | Where | Cause | Next action |
| --- | --- | --- | --- |
| `changes_requested` | Status `failure` | The latest decisive review of the reviewer or of a maintainer requests changes | Fix the change, then get a new approval from the same person, or dismiss that review |
| `current_head_approval_required` | Status `pending` | No counted approval is at this head. An approval of an earlier head does not count | Request a review of this head from the configured reviewer. See [troubleshooting](troubleshooting.md#the-gate-says-pending-and-the-review-looks-approved) |
| `approval_before_base_change` | Status `pending` | The base branch of the pull request changed after the approval, so the approval was for another diff | Review the diff against the new base, then submit a new approval. See [what an approval proves](trusted-relay.md#what-an-approval-proves) |
| `pull_request_is_draft` | Status `pending` | The pull request is a draft | Mark it ready for review |
| `reviewed_head_missing`, `reviewed_head_malformed`, `reviewed_head_mismatch`, `reviewed_head_edited` | Status `pending` | `require_reviewed_head` is on, and the approval at this head does not attest it | Submit a new approval that ends with `Reviewed-Head: <head SHA>`. See [troubleshooting](troubleshooting.md#the-gate-says-pending-with-a-reviewed_head_-reason) |
| `required_check_missing: <name>` | Status `pending` | The head is approved, but the required check has no run from GitHub Actions | Check that the name is the job name. Then close and reopen the pull request. See [troubleshooting](troubleshooting.md#the-pull-request-is-blocked-and-a-required-check-never-ran) |
| `required_check_unknown: <code>` | Status `pending` | The check runs of this head could not be read | Look up the code after the colon, then run the workflow again |
| `review_snapshot_refs_changed` | Status `pending` | The head, base or state of a pull request changed during the run | None. The next run decides |
| `review_snapshot_unavailable` | Status `pending` | A pull request with this head, or the list of pull requests, could not be read | Find the refusal line of that run and look up its code |
| `no_open_pull_carries_head` | Status `pending` | No open pull request into the base branch has this head | None. The current head gets its own status |

## Merge decision

| Code | Where | Cause | Next action |
| --- | --- | --- | --- |
| `shared_head` | Decision | Several open pull requests have this head | Keep one of them open, or give each its own commit |
| `refs_changed` | Decision | The head or the base moved during the run, or the pull request does not name the tip of the base branch | Run again. If it repeats, update the branch from the base branch |
| `pull_not_ready` | Decision | The pull request is a draft, is not open or does not target the base branch | Mark it ready, reopen it or change its base. If it needs none of these, run again |
| `pull_not_ready: merged` | `state` in `explain` | The pull request is already merged | Nothing to do |
| `pull_not_ready: closed` | `state` in `explain` | The pull request is closed and not merged | Reopen it if you still want the change |
| `pull_not_ready: draft` | `state` in `explain` | The pull request is a draft | Mark it ready for review |
| `pull_not_ready: other_base` | `state` in `explain` | The pull request does not target the base branch of the policy | Change its base to that branch, or merge it without the gate |
| `pull_not_ready: not_found` | `state` in `explain` | The repository of the policy has no pull request with this number. The number can belong to an issue | Correct the number after `--pr`, or `name` in `[repository]` |
| `mergeability_not_clean` | Decision | The forge does not report the pull request as cleanly mergeable: a conflict, a branch behind its base, branch protection, or no answer yet | Resolve conflicts, update the branch or satisfy the protection rule. If the forge had no answer yet, run again. The decision names the state: see [a pull request that is not clean](cli.md#a-pull-request-that-is-not-clean) |
| `required_check_run_missing` | Decision | A required check has no run for this head | Check that the name is the job name. Then close and reopen the pull request. See [troubleshooting](troubleshooting.md#the-pull-request-is-blocked-and-a-required-check-never-ran) |
| `required_check_not_success` | Decision | A run of a required check is not a completed success. Each job with that name must pass, in each workflow | Wait, or fix and re-run the failed job. See [check runs with one name](cli.md#check-runs-with-one-name) |
| `required_check_not_success: failed` | `state` in `explain` | A run of a required check failed | Open the failed job, fix the cause, then push or re-run the job |
| `required_check_not_success: unfinished` | `state` in `explain` | A run of a required check has not finished, and no check of this head failed | Wait for it to finish, then run `explain` again |
| `required_check_not_success: not_passed` | `state` in `explain` | A run of a required check ended without success, for example cancelled or skipped | Re-run the check. If it is always skipped, correct the job or `required_checks` |
| `additional_check_not_green` | Decision | Another check run is unfinished or failed | Wait for it, or fix it |
| `additional_check_not_green: failed` | `state` in `explain` | Another check run failed | Open the failed job, fix the cause, then push or re-run the job |
| `additional_check_not_green: unfinished` | `state` in `explain` | Another check run has not finished, and no check of this head failed | Wait for it to finish, then run `explain` again |
| `additional_check_not_green: not_passed` | `state` in `explain` | Another check run ended without success, for example cancelled or waiting for an action | Re-run the check, or do the action that it asks for |
| `review_status_not_success` | Decision | The head has no successful gate status | Run the review workflow and read its verdict |
| `untrusted_review_status` | Decision | The newest gate status was not written by GitHub Actions, or on Forgejo by the account of the token | Run the review workflow again. Find out what else writes that status |
| `additional_status_not_green` | Decision | Another commit status is not `success` | Wait for that system, or fix the failure |
| `configured_reviewer_required_for_automerge` | Decision | Only a maintainer approved. An unattended merge needs the configured reviewer | Request that reviewer's approval, or a person merges |
| `pull_request_from_fork` | Decision | The head branch is not in the gated repository, for example in a fork. A deleted fork, or an answer that does not name the repository, counts too | A person reviews and merges. This is the rule, not a fault |
| `sensitive_paths` | Decision | A changed path, old or new, is not in `[paths].ordinary` | A person reviews and merges. This is the rule, not a fault |
| `pull_text_unusable` | Decision | The forge gave no title, or a description that is not text, so the gate cannot write the text of the [squash commit](cli.md#the-squash-commit) or the [merge commit](cli.md#the-merge-commit) | Run again. If it repeats, correct the title, or a person merges |
| `head_is_behind_base` | Decision | The head does not contain the base commit | Update the branch from the base branch |
| `comparison_not_ahead`, `comparison_base_mismatch` | Decision | The comparison is not of commits ahead of the current base | Update the branch, then run again |
| `incomplete_changed_files`, `invalid_changed_file_count`, `invalid_changed_path` | Decision | The list of changed files is incomplete or has an entry that the gate cannot judge | A person reviews and merges, or make the change smaller |
| `invalid_comparison_commits`, `comparison_head_mismatch`, `invalid_head_commit_time` | Decision or refusal | The forge did not prove the commit time of the head | Run again. If it repeats, a person merges |

## A forge read or write failed

These appear as a decision, a refusal with exit 1, or inside
`required_check_unknown`.

| Code | Cause | Next action |
| --- | --- | --- |
| `github_transport_unavailable`, `forgejo_transport_unavailable` | The request did not run or got no answer: `gh` is missing, a timeout, or on Forgejo a network error | Run again. Check the network and the status of the forge |
| `github_api_failed`, `forgejo_api_failed` | The forge answered with an error or with more than 4 MiB. On GitHub also a failed `gh` call, for example without a network | Check the permissions of the workflow or token and the rate limit, then run again |
| `forge_read_time_exhausted` | Not read, because earlier reads of this run used up the time to wait for an answer | Run again when the forge answers |
| `github_response_unreadable`, `forgejo_response_unreadable` | The answer cannot be read as JSON. On GitHub it must also be UTF-8 | Run again |
| `github_check_runs_total_changed`, `github_check_runs_incomplete`, `forgejo_page_total_changed`, `forgejo_page_item_repeated`, `forgejo_pagination_incomplete` | A list changed, or was not complete, while the gate read it | Run again when the checks are quiet |
| `github_pagination_exhausted`, `forgejo_pagination_exhausted` | A list is longer than the gate reads | Close old pull requests, or a person merges this one |
| `github_page_unreadable`, `github_check_runs_unreadable`, `github_check_runs_total_unusable`, `github_status_unusable`, `forgejo_page_unreadable`, `forgejo_page_total_unusable`, `forgejo_status_unusable`, `forgejo_review_unusable`, `forgejo_run_unusable`, `forgejo_job_unusable`, `forgejo_compare_unusable`, `forgejo_settings_unusable`, `forgejo_identity_unusable` | The answer of the forge does not have the expected shape | Run again. If it repeats, report a bug with the code |
| `github_pull_unreadable`, `forgejo_pull_unreadable`, `github_pull_scope_unusable`, `forgejo_pull_scope_unusable`, `github_pull_listing_unusable`, `forgejo_pull_listing_unusable`, `github_pull_listing_head_unusable`, `forgejo_pull_listing_head_unusable` | A pull request, or the list of them, could not be used | Run again. If it repeats, a person handles that pull request |
| `github_pull_number_mismatch`, `forgejo_pull_number_mismatch` | The forge answered with another pull request than the one that the gate asked for | Run again. If it repeats, a person handles that pull request |
| `commit_time_unusable`, `invalid_head`, `pull_number_unusable`, `repository_unusable` | A commit, number or name that the gate needs is missing or malformed | Run again. If it repeats, report a bug with the code |
| `invalid_review`, `invalid_review_id`, `invalid_review_identity`, `invalid_review_commit`, `invalid_review_submitted_at`, `unknown_review_state`, `review_unusable`, `review_user_unusable`, `reviews_unusable` | A review record cannot be used | Run again. If it repeats, a person merges that pull request |
| `invalid_check_run`, `invalid_check_snapshot`, `invalid_commit_status`, `check_head_mismatch` | A check or status record cannot be used | Run again. If it repeats, report a bug with the code |
| `invalid_review_snapshot`, `invalid_maintainer_set`, `invalid_pull_snapshot`, `invalid_pull_scope` | The verdict functions got input that they cannot use | From the action, report a bug. From your own code, check the arguments |
| `maintainer_identity_unusable` | A reviewer's login cannot be used in an API path | A person merges that pull request |
| `maintainer_permission_unproven` | The permission answer does not name the same user, or names no permission | Run again |
| `forgejo_review_list_incomplete` | Forgejo counts a review that it does not return, usually a pending one of another account | Ask the author of the pending review to submit or delete it. See [the Forgejo limits](cli.md#forgejo) |
| `forgejo_files_head_mismatch` | Forgejo has not yet listed the files of the new head | Run again |
| `review_edit_state_unusable` | The body and edit time of the reviews could not be read | Run again. If it repeats, check that the token has `pull-requests: read`. See [troubleshooting](troubleshooting.md#a-run-fails-with-review_edit_state_unusable) |
| `base_change_unusable` | The forge gave an entry that the gate cannot judge in the list of events that shows the base changes of the pull request | Run again. If it repeats, a person merges that pull request |
| `review_publication_incomplete` | A status could not be written, so no success was published | Check `statuses: write`, then run again |
| `merge_not_confirmed`, `merge_postcondition_unproven` | The forge did not prove that the pull request is merged at this head into the base branch | Look at the pull request before you act |
| `forgejo_status_not_confirmed`, `comment_not_confirmed`, `issue_close_unproven` | The forge did not confirm a write | Check the write in the forge and the scopes of the token |
| `closing_issues_unreadable`, `closing_issues_unusable`, `closing_issues_incomplete` | The linked issues could not be read. The run does not fail; it sets `issues_unread` | Check the linked issues and close them by hand |
| `write_disabled`, `merge_write_refused`, `comment_write_refused`, `issue_close_refused` | The adapter refused a write without `apply`, or with unusable arguments | From your own code, check `apply` and the arguments |

## Explicit requests

These apply only with `request_sender_id`, and exit 1. Do not run the workflow
again. Read the run and the pull request first. A refused request can use up its
pull request and head, so the next request needs a new head, or a person merges.
See [explicit requests](trusted-relay.md#explicit-requests).

| Code | Cause | Next action |
| --- | --- | --- |
| `request_context_required` | A `merge` run outside the trusted dispatch | Run it from the merge workflow on `repository_dispatch` |
| `request_source_refused` | The sender, repository or event type is wrong, or the run was repeated | Send the dispatch with the token of the configured bot |
| `request_event_unusable`, `request_payload_invalid` | The event cannot be read, or `client_payload` does not have exactly the four fields | Correct the service that sends the request |
| `request_base_mismatch` | `expected_base` is not the commit of this run | Send the current tip of the base branch |
| `request_target_not_unique`, `request_target_changed` | The pull request is not the only one with that head, has moved or cannot merge cleanly | Check the pull request. Send a request for its new head |
| `request_expired` | The run is more than five minutes old | Find why the run started late |
| `request_duplicate` | An earlier run had this pull request and head | Look at that run |
| `request_history_unproven`, `request_run_unproven`, `request_time_unusable` | The run history does not prove that this is the first delivery | Keep the workflow name and history. A person merges this one |

## Command line and policy

Each exits 2. The policy codes name a field: change that field. A file that
cannot be read or is not TOML gives the error text in place of the codes
`policy_file_unreadable` and `policy_not_toml`, with the texts of these rows.

| Code | Cause | Next action |
| --- | --- | --- |
| `write_refused_outside_trusted_workflow` | `--apply` ran outside the trusted context. It has no `merge_guard_refused:` prefix | Run without `--apply`, or from the workflow that the policy names, on the protected base branch. See [writes](cli.md#writes-are-trusted-context-only) |
| `status_is_read_only` | `status` got `--apply` | Remove `--apply`. To write statuses, use `review --apply` |
| `batch_is_read_only` | `batch` got `--apply` | Remove `--apply`. To merge, use `merge --apply` |
| `explain_is_read_only` | `explain` got `--apply` | Remove `--apply`. To merge, use `merge --apply` |
| `doctor_is_read_only` | `doctor` got `--apply` | Remove `--apply`. A person changes the settings |
| `doctor_forge_unsupported` | `doctor` ran for a forge that is not GitHub | Use it with a GitHub policy only |
| `forgejo_write_unsupported` | A write to Forgejo | Remove `--apply` |
| `policy_file_unreadable` | The policy file cannot be opened: it does not exist, is no file, or its permissions do not allow it | Correct the path after `--policy`, or add the file |
| `policy_not_toml` | The policy file is not valid TOML. The error text names the line | Correct that line. Compare the file with `examples/merge-guard.toml` |
| `policy_not_utf8` | The policy file is not UTF-8 | Save it as UTF-8 |
| `policy_not_a_table`, `policy_missing_field` | The file is not a table, or a required field is absent | Compare it with `examples/merge-guard.toml` |
| `policy_unknown_field` | The release you pin does not know a field | Remove it, or pin a release that has it |
| `policy_repository_invalid` | `name` is not `OWNER/REPO` | Correct `name` |
| `policy_identity_invalid` | A branch, login, type, status context or workflow name is empty or not a string | Correct the field |
| `policy_reviewer_id_invalid` | `reviewer_id` is not a positive integer | Use the numeric user ID |
| `policy_required_checks_invalid` | `required_checks` is not a list of job names, or is empty | Name at least one job |
| `policy_ordinary_paths_invalid` | An `ordinary` entry has an unsupported form | See [the policy schema](cli.md#policy-schema) |
| `policy_dependency_exemption_invalid`, `policy_carry_unchanged_diff_invalid`, `policy_require_reviewed_head_invalid`, `policy_require_app_approval_invalid` | A switch is not `true` or `false` | Write a TOML boolean |
| `policy_reviewed_head_requires_carry_off` | `require_reviewed_head` is on and `carry_unchanged_diff` is `true` | Set `carry_unchanged_diff = false` |
| `policy_reviewed_head_forge_unsupported` | `require_reviewed_head` is on for Forgejo | Turn it off for that policy |
| `policy_merge_method_invalid` | `merge_method` is not `"squash"` or `"merge"` | Correct the value, or remove the key |
| `policy_merge_method_requires_carry_off` | `merge_method` is `"merge"` and `carry_unchanged_diff` is `true` | Set `carry_unchanged_diff = false` |
| `policy_merge_method_requires_reviewed_head` | `merge_method` is `"merge"` on GitHub and `require_reviewed_head` is not `true` | Set `require_reviewed_head = true`, or use `"squash"` |
| `policy_app_approval_requires_github_bot` | `require_app_approval` needs `forge = "github"` and a reviewer App bot of your own | Correct the forge and the reviewer fields |
| `policy_request_sender_invalid` | `request_sender_id` is not a positive integer, or is the reviewer or GitHub Actions | Use the ID of a separate bot |
| `policy_request_requires_strict_github` | Explicit requests need stricter settings | See [explicit requests](trusted-relay.md#explicit-requests) |
| `policy_forge_missing`, `policy_forge_invalid`, `policy_forge_conflict` | No forge, an unknown one, or the file and `--forge` differ | See [the forge](cli.md#the-forge) |
| `forgejo_url_missing`, `forgejo_url_invalid`, `forgejo_token_missing` | `FORGEJO_URL` or `FORGEJO_TOKEN` is absent or unusable | See [Forgejo](cli.md#forgejo) |
| `envelope_arguments`, `envelope_unreadable` | The action could not read the output of the run. `envelope_unreadable` exits 1 | Read the log of the step before. If the step before passed, report a bug |

## Setup

`doctor` gives these in its result, and exits 0. See
[the setup check](cli.md#the-setup-check).

| Code | Cause | Next action |
| --- | --- | --- |
| `setup_reviewer_mismatch` | `reviewer_id` belongs to an account with another login or type, so no approval of the reviewer counts | Correct `reviewer_id`, `reviewer_login` and `reviewer_type`. See [how to find the ID](setup.md#2-fill-the-policy) |
| `setup_repository_mismatch` | GitHub calls the repository by another name, for example in other letter case or after a rename. The gate compares exactly, so each write is refused | Set `name` in `[repository]` to the name that `names` shows |
| `setup_squash_not_allowed` | The repository does not allow squash merging, the method in the policy | Turn on "Allow squash merging" in the repository settings, or set [`merge_method = "merge"`](cli.md#the-merge-commit) |
| `setup_ruleset_blocks_squash` | A ruleset for the base branch does not allow squash merging, the method in the policy. `names` holds the number of the ruleset | Open `https://github.com/<owner>/<repo>/rules/<number>`, and add "Squash" to the allowed merge methods of the rule "Require a pull request before merging", or set [`merge_method = "merge"`](cli.md#the-merge-commit). Change a ruleset of an organization or an enterprise in the settings there |
| `setup_merge_commit_not_allowed` | The repository does not allow merge commits, the method in the policy | Turn on "Allow merge commits" in the repository settings, or set `merge_method = "squash"` |
| `setup_ruleset_blocks_merge_commit` | A ruleset for the base branch does not allow a merge commit, the method in the policy. `names` holds the number of the ruleset | Open `https://github.com/<owner>/<repo>/rules/<number>`, and add "Merge" to the allowed merge methods of the rule "Require a pull request before merging", or set `merge_method = "squash"`. Change a ruleset of an organization or an enterprise in the settings there |
| `setup_linear_history_required` | The base branch requires a linear history, so GitHub refuses the merge commit that the policy asks for. `names` holds the number of the ruleset, or the branch for the classic protection | Turn off "Require linear history" in that ruleset or protection rule, or set `merge_method = "squash"` |
| `setup_base_not_default` | `base_branch` is not the default branch, and GitHub starts the gate workflows only from the default branch | Correct `base_branch`, or change the default branch |
| `setup_base_not_protected` | The base branch has no protection, so each write of the gate is refused | [Protect the branch](setup.md#4-merge-the-files-then-protect-the-branch) |
| `setup_check_not_required` | The branch protection does not require these checks, so a person can merge without them | Check that each of them that `required_checks` names is exactly the name of a CI job. If not, correct `required_checks`. Then add them to the required status checks of the branch |
| `setup_check_source_not_actions` | The branch protection takes these checks from any source, or from an app that is not GitHub Actions | Select GitHub Actions as the source of each |
| `setup_not_strict` | GitHub can merge a branch that is behind its base, so the checks did not run on the merged code | Turn on "Require branches to be up to date before merging" |
| `setup_admins_can_bypass` | The classic branch protection does not apply its required checks to administrators | Turn on "Do not allow bypassing the above settings" in the protection rule |
| `setup_ruleset_bypass` | These rulesets have a bypass list, so their rules do not hold for everyone. Each of them has a rule that the gate needs and that nothing else enforces for everyone: a required check from GitHub Actions, an up-to-date branch, or the block of force pushes or of deletions. `names` holds the numbers of the rulesets | Open `https://github.com/<owner>/<repo>/rules/<number>` for each number, and empty its bypass list. Change a ruleset of an organization or an enterprise in the settings there |
| `setup_force_push_allowed` | The base branch accepts a force push, which can replace commits that the gate checked | Turn off "Allow force pushes", or add the ruleset rule "Block force pushes" |
| `setup_deletion_allowed` | The protection does not stop the deletion of the base branch | Turn off "Allow deletions", or add the ruleset rule "Restrict deletions" |
| `setup_workflow_missing` | The base branch has no workflow file with this name | Add the file, or correct `review_workflow` or `merge_workflow` |
| `setup_workflow_disabled` | The workflow is disabled, by a person or by GitHub, for example after a long time without activity | Enable it on the Actions page of the repository |
| `setup_workflow_never_ran` | The workflow has no run | If it is new, wait for its schedule. Otherwise compare its `on:` block with the [example](../examples/review.yml) |
| `setup_workflow_not_started` | GitHub refused to start the newest finished run for these events, before any job | Open that run on the Actions page and read its message. If you removed the trigger since then, do nothing. See [the relay](trusted-relay.md) |
| `setup_workflow_failing` | The newest 3 finished runs of the workflow all failed or timed out. Cancelled and skipped runs do not count. `names` holds the workflow file | Open the newest of those runs on the Actions page, read the failed step and correct the cause, for example a missing permission. The problem goes away when one of the newest 3 counted runs has a result other than `failure` or `timed_out`. See [a stopped gate](troubleshooting.md#the-gate-stopped) |
| `setup_pin_not_a_commit` | The workflow uses the action by a tag, a branch, a short SHA or the zeros of the example | Pin the full commit SHA of a release. See [updating the action](pin-bump.md#updating-the-action) |
| `setup_pins_differ` | The workflows use different commits of the action | Change every pin in one pull request |
| `setup_pin_not_found` | The workflow does not use the action directly: it runs a local copy or a reusable workflow | Nothing, when that is what you want. `doctor` cannot tell which release runs |
| `setup_answer_unusable` | The answer of GitHub does not have the expected shape, or does not show the setting to this token | Run again with a token that has the permissions in `needs`, or with the token of an administrator. If it repeats, report a bug with the code |

## Classifier

`scripts/assurance.py` prints these as `merge_guard_refused:` and exits 2. The
[refusal reasons](classifier-rules.md#refusal-reasons) give each condition in full.

| Code | Cause | Next action |
| --- | --- | --- |
| `rules_required` | No rule set was given | Pass `--rules FILE`, or `rules=` in code |
| `rules_unreadable`, `rules_not_toml` | The rule file cannot be read or parsed | Correct the path or the file |
| `rules_wrong_type`, `rules_unknown_field`, `rules_missing_section`, `rules_missing_field`, `rules_class_invalid`, `rules_entry_invalid` | The rule file does not follow the format. The detail names the place | Correct that place |
| `rules_rule_id_empty`, `rules_rule_id_invalid`, `rules_rule_id_duplicate` | A rule `id` is empty, has a character that is not allowed or is used twice | Give each rule its own plain `id` |
| `path_quoted` | Git printed a changed path in quotes | List the paths as [the classifier rules](classifier-rules.md#listing-the-changed-paths) say |

## Batch plan

The functions in `merge_guard/batch.py` give these codes. The read-only command
[`batch`](cli.md#the-batch-preview) returns only those marked "Command": `plan` gives
each pull request that is not in the batch one reason. "Function" means that only a
caller of the functions sees the code: as a reason of `plan`, or as an error. The
command finds a shared head and a cut-off file list earlier and reports them as
`shared_head` and `incomplete_changed_files`. See [batch design](design/batch.md).

| Code | Where | Cause | Next action |
| --- | --- | --- | --- |
| `batch_alone` | Command, left out | Only one pull request could be in the batch | Merge it as usual |
| `batch_head_shared` | Function, left out | Several pull requests have this head | Keep one of them open, or give each its own commit |
| `batch_paths_unknown` | Function, left out | The list of changed paths is unknown or cut off | Handle this pull request alone |
| `batch_sensitive` | Command, left out | The change needs a human decision | A person reviews and merges it alone |
| `batch_path_shared` | Command, left out | It changes a path of an older member, or a file and a folder have one name | Let it land after the batch |
| `batch_full` | Command, left out | The batch has the maximum number of members | Put it in a later batch |
| `batch_conflict: pull request #<number>` | Function, error | This pull request conflicts with the base or with an older member | Leave it out, or resolve the conflict |
| `batch_size_invalid` | Function, error | The maximum size is not an integer of 2 or more, or `split` got one member | Correct the argument |
| `batch_candidate_invalid` | Function, error | A candidate or the base commit is malformed, a number repeats or there is no member | Correct the arguments |
| `batch_clone_shallow` | Function, error | The clone is shallow | Fetch the full history |
| `batch_git_failed` | Function, error | A git command did not run, timed out or failed | Use git 2.41 or later and a clone with every object |
| `batch_tree_mismatch` | Function, error | The tree is not the tree that the members give | Do not merge it. Build the combined tree again |

## Merge executor operations

The wrapper in `merge_guard/operations.py` gives the `operations_` codes as an error to its
caller. Only the [rehearsal](queue-rehearsal.md) uses the wrapper, with recorded answers, and
it shows such an error as a failed read or write. See [the operations](executor-operations.md).
The command of [the queue order](queue-order.md) gives `queue_listing_unusable`, and the
commands of [the queue evidence](queue-evidence.md) and [the parks](queue-parks.md#the-command)
give `queue_inspection_unusable`. The rehearsal gives `queue_listing_unusable` and
`queue_answers_unusable`.

| Code | Cause | Next action |
| --- | --- | --- |
| `operations_incomplete` | The adapter lacks a member, or the member cannot be called. No member was called. The detail names them | Add the members to the adapter |
| `operations_input_unusable` | A repository key, pull request number, SHA argument, switch or description list is malformed. The adapter was not called. The detail names the argument | Correct the argument |
| `operations_answer_unusable` | The answer of the adapter has no usable `ok` or `code`. The outcome is unknown. The detail names the operation | Read the pull request again before a second write, then correct the adapter |
| `queue_listing_unusable` | The listing cannot be read, is above 4 MiB, is not a JSON object with `ok` true or has a pull request number that is no positive integer | Get a new listing. Check the adapter |
| `queue_inspection_unusable` | The file given as `--inspected` cannot be read, is above 4 MiB, is not a JSON object with `ok` of `true`, or has a list or an object in a key that is looked up in a set of texts, for example `blocking_reason` or `ci_run_conclusion`. Other wrong values are compared as they are and are not refused | Give the unchanged answer of a successful `inspect` |
| `queue_answers_unusable` | The file given as `--answers` cannot be read, is above 4 MiB, is not a JSON object with `ok` of `true`, has a section that is not an object, or has a value that is too deep to log | Correct the answers file |

## Release actions

The line starts with `release_<action>_refused:`. A refused release stays a
draft, except for `not_immutable`. See [release actions](release-actions.md).

| Code | Cause | Next action |
| --- | --- | --- |
| `not_a_release_tag` | The run is not on a `vMAJOR.MINOR.PATCH` tag | Run the release workflow on such a tag |
| `main_missing` | The checkout has no `origin/main` | The default branch must be `main` |
| `tag_missing`, `tags_unreadable` | The tag or the list of tags cannot be read | Check that the tag exists, then run the failed jobs again |
| `tag_annotated`, `tag_not_on_main`, `version_mismatch` | The tag is annotated, is not on `main` or does not match the version files | Fix on `main` and release the next version. Never move a tag |
| `commit_mismatch`, `tag_moved` | The tag does not name the commit of this run | Find out why the tag moved. Release the next version |
| `github_failed` | A GitHub API call failed. The line has the answer | Fix that cause, then run the failed jobs again |
| `files_invalid` | The `files` input is not `true` or `false` | Write `"true"` or `"false"` in the calling workflow |
| `file_unusable`, `files_missing` | The build jobs gave no files, a `SHA256SUMS` of their own, or a file with an unsafe name | Correct the build job |
| `file_duplicate` | Two `release-*` artifacts hold a file with the same name | Give each file its own name in the build jobs, then release the next version |
| `pypi_mismatch` | PyPI does not serve exactly the built wheels and the sdist, if any. Or the run built no wheel of the project | Run the failed jobs again. If the bytes differ, release the next version. Without a wheel, correct `pypi-project` or the build job |
| `release_missing` | Not exactly one release has the tag | See [the failed release-please job](release-actions.md#the-release-please-job-failed) |
| `assets_mismatch` | The release does not hold exactly the built files | For a draft, run the failed jobs again. For a published release, release the next version |
| `prerelease` | The release of the tag is a pre-release | Clear the pre-release flag of the draft, then run the failed jobs again |
| `not_immutable` | The release is public but can still change | Turn on immutable releases before the next release |
| `release_python_refused` | The build did not give one wheel and one sdist | Correct the package build |
| `release_image_refused` | The image could not be checked or tagged. The line says why | Follow that line, then run the failed jobs again |

## Go actions

The line starts with `release_go_refused:` or `go_check_refused:`. Nothing is published:
correct the cause and run the job again. See [Go programs](release-actions.md#go-programs).

| Code | Cause | Next action |
| --- | --- | --- |
| `go_missing` | `go` is not on `PATH` | Run `actions/setup-go` before the action |
| `version_invalid`, `packages_invalid`, `targets_invalid`, `version_variable_invalid`, `duration_invalid`, `fuzz_invalid` | An input does not have its form | Correct the input |
| `working_directory_missing` | `working-directory` is not a directory | Correct the input |
| `output_inside_checkout`, `output_exists` | `output` is in the checkout, or holds a result already | Name an empty directory outside the checkout |
| `command_failed`, `check_failed` | A command failed. Its output is above the line | Fix what it reports |
| `package_invalid` | A package is not a main package, two have the same name, or one is named `licenses` | Correct `packages` |
| `version_unproven` | The program does not record the version of an unmodified checkout | Fetch the tags, keep the checkout clean, or name a `version-variable` |
| `version_variable_unknown` | The linker did not set the variable | Name a string variable that the program uses |
| `license_missing` | A module or the repository has no `LICENSE` or `COPYING` file | Add the file, or remove the dependency |
| `unformatted` | `gofmt` would change the named files | Run `gofmt -w` on them |
| `fuzz_missing` | The package has no fuzz test with that name | Correct `fuzz` |
