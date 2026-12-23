"""Tests for ``scripts.assurance``, the R×C change classifier.

Pure-function tests only -- no worktree, no forge, no git subprocess. The
end-to-end operation that derives changed paths and the bounded diff shape
belongs to whoever calls this module; the classifier never reads them itself.
The one exception is the entrypoint class at the end, which pins the line
format a caller that executes this file depends on.

The paths and rule IDs are the example layout of ``scripts/reference-rules.toml``.
The classifier has no rule set of its own, so every call passes that file
explicitly, loaded once as ``REFERENCE``. The section labels in these docstrings
are the vocabulary of the specification this classifier was extracted from; see
the module docstring's provenance note.
"""

from __future__ import annotations

import contextlib
import io
import unittest
from dataclasses import replace

from scripts import assurance

#: The example layout, the rule set every call below classifies against.
REFERENCE = assurance.load_rules(assurance.REFERENCE_RULES_PATH)


class ClassifyChangeC1PathRuleTests(unittest.TestCase):
    """One test per §7.5 C1 rule ID, each asserting the exact matched set."""

    def _classify(self, paths):
        return assurance.classify_change(frozenset(paths), [], rules=REFERENCE)

    def test_gate_authority_shim(self):
        result = self._classify({"tools-config/scripts/gate_cli.py"})
        self.assertEqual(result.gate_class, "C1")
        self.assertIn("C1-GATE-AUTHORITY", result.matched_rule_ids)

    def test_gate_authority_package(self):
        result = self._classify({"tools-config/scripts/gate/catalog.py"})
        self.assertEqual(result.gate_class, "C1")
        self.assertIn("C1-GATE-AUTHORITY", result.matched_rule_ids)

    def test_gate_authority_server(self):
        result = self._classify({"services/servers/gate_server.py"})
        self.assertIn("C1-GATE-AUTHORITY", result.matched_rule_ids)

    def test_gate_authority_classifier_file_itself(self):
        """§15 negative test: the classifier changing its own rules is
        C1-triggering -- covered by the gate/ prefix, not a special case,
        but named explicitly since §15 lists it as its own required test."""
        result = self._classify({"tools-config/scripts/gate/assurance.py"})
        self.assertEqual(result.gate_class, "C1")
        self.assertIn("C1-GATE-AUTHORITY", result.matched_rule_ids)

    def test_repository_authority_repos_yaml(self):
        result = self._classify({"repos.yaml"})
        self.assertEqual(result.matched_rule_ids, ("C1-REPOSITORY-AUTHORITY",))

    def test_the_github_workflow_path_is_not_ci_trust(self):
        """The pull-request CI of the example layout runs from
        .forgejo/workflows/, so a .github/workflows/ path takes the C2
        default. The Forgejo path below carries the C1-CI-TRUST rule."""
        result = self._classify({".github/workflows/checks.yml"})
        self.assertEqual(result.gate_class, "C2")
        self.assertNotIn("C1-CI-TRUST", result.matched_rule_ids)

    def test_ci_trust_recognises_the_live_forgejo_workflow(self):
        """The workflow that judges a pull request is C1.

        `.forgejo/workflows/checks.yml` is the workflow that judges a pull
        request on the forge. If editing it took the C2 default, the
        strongest assurance class would stop covering the trust boundary it
        exists for, silently. The Forgejo prefix is the whole rule.
        """
        result = self._classify({".forgejo/workflows/checks.yml"})
        self.assertEqual(result.gate_class, "C1")
        self.assertEqual(result.matched_rule_ids, ("C1-CI-TRUST",))

    def test_ci_trust_does_not_sweep_the_whole_forgejo_directory(self):
        """A prefix, not the dot-directory: sibling Forgejo configuration that
        is not a workflow keeps the C2 default."""
        result = self._classify({".forgejo/issue_template.md"})
        self.assertEqual(result.gate_class, "C2")
        self.assertNotIn("C1-CI-TRUST", result.matched_rule_ids)

    def test_ci_trust_repository_ci_entrypoint(self):
        """The repository-owned CI entrypoint is C1.

        scripts/run-checks is the single definition that CI and a terminal
        both call, and the workflows invoke it. Changing it changes what CI
        trusts, exactly like a workflow change.
        """
        result = self._classify({"scripts/run-checks"})
        self.assertEqual(result.gate_class, "C1")
        self.assertEqual(result.matched_rule_ids, ("C1-CI-TRUST",))

    def test_ci_trust_covers_what_the_entrypoint_runs_under(self):
        """The entrypoint's own machinery is CI trust, not ordinary code.

        scripts/check-env is sourced by run-checks and owns the
        environment every check runs under; scripts/check_lease.py gates
        every pytest check through the conftest adapters. A change to either
        changes what the trusted entrypoint does, so neither can sit at the
        C2 default while run-checks is C1.
        """
        for path in (
            "scripts/check-env",
            "scripts/check_lease.py",
            "scripts/refresh-deps.sh",
            "scripts/tool_policy.py",
        ):
            with self.subTest(path=path):
                result = self._classify({path})
                self.assertEqual(result.gate_class, "C1")
                self.assertEqual(result.matched_rule_ids, ("C1-CI-TRUST",))

    def test_ci_trust_entrypoint_does_not_sweep_sibling_scripts(self):
        """Only the exact entrypoint is C1, never a scripts/ prefix.

        A sibling repository script is ordinary code and keeps the C2
        default; the entrypoint rule must not silently absorb the whole
        directory it lives in.
        """
        result = self._classify({"scripts/format-code"})
        self.assertEqual(result.gate_class, "C2")
        self.assertNotIn("C1-CI-TRUST", result.matched_rule_ids)

    def test_ci_trust_entrypoint_mixed_with_sibling_is_still_c1(self):
        """A change touching both the entrypoint and an ordinary script is
        C1 by the mixed-change combining rule."""
        result = self._classify({"scripts/run-checks", "scripts/format-code"})
        self.assertEqual(result.gate_class, "C1")
        self.assertIn("C1-CI-TRUST", result.matched_rule_ids)

    def test_secrets_permissions_credential_routing(self):
        result = self._classify({"shared/config/secret-sources.yaml"})
        self.assertEqual(result.matched_rule_ids, ("C1-SECRETS-PERMISSIONS",))

    def test_secrets_permissions_settings_files(self):
        for path in (".claude/settings.json", "apps/web/settings.json"):
            with self.subTest(path=path):
                result = self._classify({path})
                self.assertEqual(result.matched_rule_ids, ("C1-SECRETS-PERMISSIONS",))

    def test_network_hypervisor_vm_prefix(self):
        result = self._classify({"services/servers/vm_broker_worker.py"})
        self.assertEqual(result.matched_rule_ids, ("C1-NETWORK-HYPERVISOR",))

    def test_deploy_activate_deploy_script(self):
        result = self._classify({"tools-config/scripts/deploy.py"})
        self.assertEqual(result.matched_rule_ids, ("C1-DEPLOY-ACTIVATE",))

    def test_deploy_activate_rollout_prefix(self):
        result = self._classify({"tools-config/scripts/rollout/planning.py"})
        self.assertEqual(result.matched_rule_ids, ("C1-DEPLOY-ACTIVATE",))

    def test_automation_runtime_role_change(self):
        result = self._classify({"infra/roles/vm_firewall/tasks/main.yml"})
        self.assertEqual(result.matched_rule_ids, ("C1-AUTOMATION-RUNTIME",))

    def test_automation_runtime_mobile_role_input(self):
        result = self._classify({"apps/mobile/role/templates/settings.json.j2"})
        self.assertEqual(result.matched_rule_ids, ("C1-AUTOMATION-RUNTIME",))
        extension = self._classify({"apps/mobile/extensions/widget.js"})
        self.assertEqual(extension.gate_class, "C2")

    def test_automation_runtime_api_and_worker_role_inputs(self):
        for path in (
            "apps/api/role/templates/config.toml.j2",
            "apps/api/role/files/requirements.toml",
            "apps/api/role/vars/main.yml",
            "apps/worker/role/templates/base.patch.yml.j2",
            "apps/worker/role/templates/queue.patch.yml.j2",
        ):
            with self.subTest(path=path):
                result = self._classify({path})
                self.assertEqual(result.matched_rule_ids, ("C1-AUTOMATION-RUNTIME",))

    def test_automation_runtime_exempts_tests_only(self):
        result = self._classify({"infra/tests/test_roles.py"})
        self.assertEqual(result.gate_class, "C2")

    def test_automation_runtime_web_role_inputs_not_web_scripts(self):
        for path in (
            "apps/web/role/templates/desktop-settings.json.j2",
            "apps/web/role/files/access-rules.json",
            "apps/web/role/files/web/settings.local.json",
        ):
            with self.subTest(path=path):
                result = self._classify({path})
                self.assertEqual(result.matched_rule_ids, ("C1-AUTOMATION-RUNTIME",))
        for path in (
            "apps/web/scripts/build.py",
            "apps/web/scripts/lint.py",
            "apps/web/scripts/serve.py",
            "apps/web/role/files/web/agents/helper.md",
        ):
            with self.subTest(path=path):
                self.assertEqual(self._classify({path}).gate_class, "C2")

    def test_automation_runtime_exempts_docs_only(self):
        result = self._classify({"infra/README.md"})
        self.assertEqual(result.gate_class, "C2")

    def test_automation_runtime_mixed_test_and_role_still_c1(self):
        """One non-exempt path escalates the whole change, per §7.5's
        "mixed changes containing any C1 trigger" combining rule."""
        result = self._classify({
            "infra/tests/test_roles.py",
            "infra/roles/vm_firewall/tasks/main.yml",
        })
        self.assertEqual(result.gate_class, "C1")
        self.assertIn("C1-AUTOMATION-RUNTIME", result.matched_rule_ids)

    def test_multiple_rules_all_reported(self):
        result = self._classify({"repos.yaml", ".forgejo/workflows/checks.yml"})
        self.assertEqual(
            result.matched_rule_ids, ("C1-CI-TRUST", "C1-REPOSITORY-AUTHORITY")
        )

    def test_mixed_c1_and_unrelated_path_still_c1(self):
        result = self._classify({"repos.yaml", "README.md"})
        self.assertEqual(result.gate_class, "C1")


class ClassifyChangeDiffShapeTests(unittest.TestCase):
    def _assert_unparseable(self, raw, numstat=()):
        """The records alone make the change C1: no path rule matches README.md."""
        result = assurance.classify_change(
            frozenset({"README.md"}), raw, numstat, rules=REFERENCE
        )
        self.assertEqual(
            result, assurance.ClassificationResult("C1", ("C1-UNKNOWN-CONTRADICTORY",))
        )

    def test_symlink_mode_triggers_unknown_contradictory(self):
        raw = [":000000 120000 000000 abc1234 A\tsome/symlink"]
        result = assurance.classify_change(frozenset({"some/symlink"}), raw, rules=REFERENCE)
        self.assertEqual(result.gate_class, "C1")
        self.assertIn("C1-UNKNOWN-CONTRADICTORY", result.matched_rule_ids)

    def test_submodule_mode_triggers_unknown_contradictory(self):
        raw = [":000000 160000 000000 abc1234 A\tvendor/sub"]
        result = assurance.classify_change(frozenset({"vendor/sub"}), raw, rules=REFERENCE)
        self.assertIn("C1-UNKNOWN-CONTRADICTORY", result.matched_rule_ids)

    def test_removing_or_replacing_a_symlink_or_submodule_is_c1(self):
        for old_mode in ("120000", "160000"):
            for new_mode, status in (("000000", "D"), ("100644", "T")):
                with self.subTest(old_mode=old_mode, new_mode=new_mode):
                    self._assert_unparseable(
                        [f":{old_mode} {new_mode} abc1234 def5678 {status}\tREADME.md"]
                    )

    def test_ordinary_file_mode_does_not_trigger(self):
        raw = [":100644 100644 abc1234 def5678 M\tREADME.md"]
        result = assurance.classify_change(frozenset({"README.md"}), raw, rules=REFERENCE)
        self.assertEqual(result.gate_class, "C2")

    def test_unparseable_diff_line_is_conservative_c1(self):
        result = assurance.classify_change(
            frozenset({"README.md"}), ["not a raw diff line"], rules=REFERENCE
        )
        self.assertEqual(result.gate_class, "C1")
        self.assertIn("C1-UNKNOWN-CONTRADICTORY", result.matched_rule_ids)

    def test_short_diff_record_is_conservative_c1(self):
        result = assurance.classify_change(
            frozenset({"README.md"}), [":100644 100644 M\tREADME.md"], rules=REFERENCE
        )
        self.assertEqual(result.gate_class, "C1")

    def test_raw_record_without_a_tab_is_conservative_c1(self):
        """Five header fields but no tab, so no path: a record cut short."""
        self._assert_unparseable([":100644 100644 abc1234 def5678 M"])

    def test_raw_record_with_an_empty_path_is_conservative_c1(self):
        self._assert_unparseable([":100644 100644 abc1234 def5678 M\t"])

    def test_raw_header_with_more_than_five_fields_is_conservative_c1(self):
        """A raw header has exactly five fields; a sixth is not a record this
        check knows how to read, even when the path that follows is intact."""
        self._assert_unparseable([":100644 100644 abc1234 def5678 M extra\tREADME.md"])

    def test_blank_lines_ignored(self):
        result = assurance.classify_change(frozenset({"README.md"}), ["", ""], rules=REFERENCE)
        self.assertEqual(result.gate_class, "C2")

    def test_binary_file_triggers_unknown_contradictory(self):
        """§15 negative test: a binary diff. Invisible to the raw-diff mode
        check (a binary file's mode is an ordinary 100644) -- only numstat's
        '-' placeholder reveals it."""
        raw = [":100644 100644 abc1234 def5678 M\tassets/logo.png"]
        numstat = ["-\t-\tassets/logo.png"]
        result = assurance.classify_change(
            frozenset({"assets/logo.png"}), raw, numstat, rules=REFERENCE
        )
        self.assertEqual(result.gate_class, "C1")
        self.assertIn("C1-UNKNOWN-CONTRADICTORY", result.matched_rule_ids)

    def test_ordinary_numstat_does_not_trigger(self):
        raw = [":100644 100644 abc1234 def5678 M\tREADME.md"]
        numstat = ["3\t1\tREADME.md"]
        result = assurance.classify_change(
            frozenset({"README.md"}), raw, numstat, rules=REFERENCE
        )
        self.assertEqual(result.gate_class, "C2")

    def test_unparseable_numstat_line_is_conservative_c1(self):
        raw = [":100644 100644 abc1234 def5678 M\tREADME.md"]
        result = assurance.classify_change(
            frozenset({"README.md"}), raw, ["not a numstat line"], rules=REFERENCE
        )
        self.assertEqual(result.gate_class, "C1")
        self.assertIn("C1-UNKNOWN-CONTRADICTORY", result.matched_rule_ids)

    def test_numstat_record_with_an_empty_path_is_conservative_c1(self):
        raw = [":100644 100644 abc1234 def5678 M\tREADME.md"]
        self._assert_unparseable(raw, ["1\t2\t"])

    def test_numstat_count_that_is_not_a_number_is_conservative_c1(self):
        """Only ``-`` stands in for a count. Any other count that is not a plain
        non-negative integer is a malformed record, in either column. The last
        two pass ``str.isdigit`` but are not the ASCII digits git writes."""
        raw = [":100644 100644 abc1234 def5678 M\tREADME.md"]
        for count in ("abc", "", "-1", "+1", "1.5", " 1", "\u00b2", "\u0663"):
            for numstat in (f"{count}\t1\tREADME.md", f"1\t{count}\tREADME.md"):
                with self.subTest(numstat=numstat):
                    self._assert_unparseable(raw, [numstat])

    def test_well_formed_records_are_not_contradictory(self):
        """What git writes, including a rename (two paths) and zero counts,
        must stay parseable, or every such change would be C1."""
        raw = [
            ":100644 100644 abc1234 def5678 M\tREADME.md",
            ":100644 100644 abc1234 def5678 R100\tdocs/old.md\tdocs/new.md",
            ":000000 100644 0000000 def5678 A\tdocs/added.md",
        ]
        numstat = ["0\t0\tREADME.md", "12\t3405\tdocs/{old.md => new.md}"]
        result = assurance.classify_change(
            frozenset({"README.md"}), raw, numstat, rules=REFERENCE
        )
        self.assertEqual(result, assurance.ClassificationResult("C2", ("DEFAULT-C2",)))

    def test_no_numstat_supplied_defaults_to_empty(self):
        """The numstat parameter is optional -- callers that never pass it
        (matching classify_change's pre-2.5 signature) see no behavior
        change from its absence."""
        raw = [":100644 100644 abc1234 def5678 M\tREADME.md"]
        result = assurance.classify_change(frozenset({"README.md"}), raw, rules=REFERENCE)
        self.assertEqual(result.gate_class, "C2")


class ClassifyChangeMissingBaseTests(unittest.TestCase):
    def test_none_changed_paths_is_c1_unknown_contradictory(self):
        result = assurance.classify_change(None, [], rules=REFERENCE)
        self.assertEqual(
            result, assurance.ClassificationResult("C1", ("C1-UNKNOWN-CONTRADICTORY",))
        )


class ClassifyChangeDefaultC2Tests(unittest.TestCase):
    def test_empty_change_is_default_c2(self):
        result = assurance.classify_change(frozenset(), [], rules=REFERENCE)
        self.assertEqual(result, assurance.ClassificationResult("C2", ("DEFAULT-C2",)))

    def test_ordinary_source_file_is_default_c2(self):
        result = assurance.classify_change(
            frozenset({"services/servers/search_server.py"}), [], rules=REFERENCE
        )
        self.assertEqual(result.gate_class, "C2")
        self.assertEqual(result.matched_rule_ids, ("DEFAULT-C2",))


class C3AllowlistTests(unittest.TestCase):
    """§7.5/§15: the model-definition-only rule must never fire while its
    allowlist is empty, including for a plausible-looking candidate path."""

    def test_plausible_profile_path_still_falls_through_to_c2(self):
        result = assurance.classify_change(
            frozenset({"example/config/profiles/build/SOUL.md"}), [], rules=REFERENCE
        )
        self.assertEqual(result.gate_class, "C2")

    def test_the_reference_set_has_empty_allowlists(self):
        self.assertEqual(REFERENCE.model_files, frozenset())
        self.assertEqual(REFERENCE.model_fields, frozenset())


class MonotonicClassTests(unittest.TestCase):
    def test_stronger_orders_c1_over_c2_over_c3(self):
        self.assertEqual(assurance.stronger("C1", "C2"), "C1")
        self.assertEqual(assurance.stronger("C2", "C1"), "C1")
        self.assertEqual(assurance.stronger("C2", "C3"), "C2")
        self.assertEqual(assurance.stronger("C3", "C2"), "C2")
        self.assertEqual(assurance.stronger("C3", "C3"), "C3")
        self.assertEqual(assurance.stronger("C1", "C1"), "C1")

    def test_effective_class_with_no_proposal(self):
        self.assertEqual(assurance.effective_class("C2", None), "C2")

    def test_proposal_can_raise_effective_class(self):
        self.assertEqual(assurance.effective_class("C2", "C1"), "C1")

    def test_proposal_cannot_lower_effective_class(self):
        self.assertEqual(assurance.effective_class("C1", "C3"), "C1")

    def test_matching_proposal_is_a_no_op(self):
        self.assertEqual(assurance.effective_class("C2", "C2"), "C2")


class AssuranceRouteTests(unittest.TestCase):
    def test_c1_is_always_tests_and_review(self):
        self.assertEqual(
            assurance.assurance_route_for("C1", frozenset({"repos.yaml"}), rules=REFERENCE),
            "tests_and_review",
        )
        self.assertEqual(
            assurance.assurance_route_for("C1", None, rules=REFERENCE), "tests_and_review"
        )

    def test_c3_is_tests_only(self):
        self.assertEqual(
            assurance.assurance_route_for("C3", frozenset({"x.md"}), rules=REFERENCE), "tests"
        )

    def test_c2_doc_only_is_review(self):
        self.assertEqual(
            assurance.assurance_route_for(
                "C2", frozenset({"docs/plans/foo.md", "README.md"}), rules=REFERENCE
            ),
            "review",
        )

    def test_c2_openspec_prefix_counts_as_doc_only(self):
        self.assertEqual(
            assurance.assurance_route_for(
                "C2", frozenset({"tools-config/openspec/changes/x/tasks.md"}), rules=REFERENCE
            ),
            "review",
        )

    def test_c2_mixed_code_and_docs_is_tests_and_review(self):
        self.assertEqual(
            assurance.assurance_route_for(
                "C2", frozenset({"README.md", "tools-config/scripts/foo.py"}), rules=REFERENCE
            ),
            "tests_and_review",
        )

    def test_c2_code_only_is_tests_and_review_default(self):
        self.assertEqual(
            assurance.assurance_route_for(
                "C2", frozenset({"tools-config/scripts/foo.py"}), rules=REFERENCE
            ),
            "tests_and_review",
        )

    def test_c2_empty_changed_paths_is_tests_and_review_default(self):
        self.assertEqual(
            assurance.assurance_route_for("C2", frozenset(), rules=REFERENCE), "tests_and_review"
        )
        self.assertEqual(
            assurance.assurance_route_for("C2", None, rules=REFERENCE), "tests_and_review"
        )

    def test_one_shot_iterable_is_routed_like_a_set(self):
        """The quoted-path check reads the paths, so what follows it must read
        its result: a generator is empty the second time."""
        for path, route in (
            ("README.md", "review"),
            ("tools-config/scripts/foo.py", "tests_and_review"),
        ):
            with self.subTest(path=path):
                paths = (item for item in [path])
                self.assertEqual(
                    assurance.assurance_route_for("C2", paths, rules=REFERENCE), route
                )

    def test_one_shot_iterable_is_classified_like_a_set(self):
        paths = (item for item in ["repos.yaml"])
        result = assurance.classify_change(paths, [], rules=REFERENCE)
        self.assertEqual(result.matched_rule_ids, ("C1-REPOSITORY-AUTHORITY",))


class RequiredCheckProfileTests(unittest.TestCase):
    def test_not_onboarded_is_always_null(self):
        for change_class in ("C1", "C2", "C3"):
            self.assertIsNone(
                assurance.required_check_profile_for(change_class, "not_onboarded")
            )

    def test_required_maps_class_to_profile_name(self):
        self.assertEqual(assurance.required_check_profile_for("C1", "required"), "checks/c1")
        self.assertEqual(assurance.required_check_profile_for("C2", "required"), "checks/c2")
        self.assertEqual(assurance.required_check_profile_for("C3", "required"), "checks/c3")

    def test_advisory_also_maps_class_to_profile_name(self):
        self.assertEqual(assurance.required_check_profile_for("C2", "advisory"), "checks/c2")


class IndependentReviewRequiredTests(unittest.TestCase):
    def test_review_routes_require_independent_review(self):
        self.assertTrue(assurance.independent_review_required_for("review"))
        self.assertTrue(assurance.independent_review_required_for("tests_and_review"))

    def test_tests_only_route_does_not(self):
        self.assertFalse(assurance.independent_review_required_for("tests"))


class C3RuleStructureTests(unittest.TestCase):
    """§15: "the model-definition-only C3 rule rejects every adjacent
    unsafe variation." The reference set's allowlist is empty (see assurance.py's
    module docstring), so this exercises the rule's actual logic through a rule
    set whose allowlists are filled in (``dataclasses.replace``) -- the only way
    §15's C3 negative tests can be written meaningfully at all.
    """

    MODEL_FILE = "example/config/profiles/test-agent/model.yaml"

    def setUp(self):
        self.rules = replace(
            REFERENCE,
            model_files=frozenset({self.MODEL_FILE}),
            model_fields=frozenset({"model", "provider"}),
        )

    def test_approved_file_and_approved_field_is_c3(self):
        result = assurance.classify_change(
            frozenset({self.MODEL_FILE}), [],
            field_diffs={self.MODEL_FILE: frozenset({"model"})},
            rules=self.rules,
        )
        self.assertEqual(result.gate_class, "C3")
        self.assertEqual(result.matched_rule_ids, ("C3-MODEL-DEFINITION-ONLY",))

    def test_unapproved_field_falls_through_to_c2(self):
        """§15 negative test: model file changes an unapproved field."""
        result = assurance.classify_change(
            frozenset({self.MODEL_FILE}), [],
            field_diffs={self.MODEL_FILE: frozenset({"tool_permissions"})},
            rules=self.rules,
        )
        self.assertEqual(result.gate_class, "C2")

    def test_mixed_approved_and_unapproved_field_falls_through(self):
        result = assurance.classify_change(
            frozenset({self.MODEL_FILE}), [],
            field_diffs={self.MODEL_FILE: frozenset({"model", "tool_permissions"})},
            rules=self.rules,
        )
        self.assertEqual(result.gate_class, "C2")

    def test_generated_consumer_alongside_model_definition_falls_through(self):
        """§15 negative test: generated consumer changed alongside model
        definition. Caught by condition 1 alone -- the consumer path is
        never itself in the approved-files allowlist."""
        result = assurance.classify_change(
            frozenset({self.MODEL_FILE, "example/config/generated_consumer.yaml"}), [],
            field_diffs={self.MODEL_FILE: frozenset({"model"})},
            rules=self.rules,
        )
        self.assertEqual(result.gate_class, "C2")

    def test_every_approved_file_needs_its_own_field_diff(self):
        second = "example/config/profiles/second-agent/model.yaml"
        result = assurance.classify_change(
            frozenset({self.MODEL_FILE, second}), [],
            field_diffs={self.MODEL_FILE: frozenset({"model"})},
            rules=replace(self.rules, model_files=frozenset({self.MODEL_FILE, second})),
        )
        self.assertEqual(result.gate_class, "C2")

    def test_approved_fields_do_not_make_another_file_c3(self):
        other = "example/config/generated_consumer.yaml"
        result = assurance.classify_change(
            frozenset({self.MODEL_FILE, other}), [],
            field_diffs={path: frozenset({"model"}) for path in (self.MODEL_FILE, other)},
            rules=self.rules,
        )
        self.assertEqual(result.gate_class, "C2")

    def test_no_field_diffs_supplied_never_grants_c3(self):
        """A real caller can never supply field_diffs for a path that fails
        condition 1 -- condition 1 alone must never be enough."""
        result = assurance.classify_change(
            frozenset({self.MODEL_FILE}), [], field_diffs=None, rules=self.rules
        )
        self.assertEqual(result.gate_class, "C2")

    def test_permission_or_secret_path_mixed_with_c3_candidate_is_c1(self):
        """§15 negative test: permission or secret path mixed with a C3
        candidate. C1 checks run first and win regardless of how the C3
        rule itself would have resolved."""
        result = assurance.classify_change(
            frozenset({self.MODEL_FILE, ".claude/settings.json"}), [],
            field_diffs={self.MODEL_FILE: frozenset({"model"})},
            rules=self.rules,
        )
        self.assertEqual(result.gate_class, "C1")
        self.assertIn("C1-SECRETS-PERMISSIONS", result.matched_rule_ids)

    def test_workflow_file_mixed_with_c3_candidate_is_c1(self):
        result = assurance.classify_change(
            frozenset({self.MODEL_FILE, ".forgejo/workflows/checks.yml"}), [],
            field_diffs={self.MODEL_FILE: frozenset({"model"})},
            rules=self.rules,
        )
        self.assertEqual(result.gate_class, "C1")
        self.assertIn("C1-CI-TRUST", result.matched_rule_ids)


# One negative case the classifier cannot answer belongs to the layer above
# it: whether a repository whose control policy closes its mutation map is
# refused a governed merge is a question about that policy, not about a
# changed-path set. It is not duplicated here because this module has no
# opinion on it.


class EntryPointTests(unittest.TestCase):
    """The one contract that is not a pure function: a caller may execute this
    file with changed paths on stdin and read ``<rule_id>\\t<path>`` rows."""

    def _run(self, lines):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = assurance.main(lines, ("--rules", str(assurance.REFERENCE_RULES_PATH)))
        return status, out.getvalue().splitlines()

    def test_one_row_per_matching_path_and_rule(self):
        status, rows = self._run([
            "tools-config/scripts/gate/assurance.py\n",
            "README.md\n",
        ])
        self.assertEqual(status, 0)
        self.assertEqual(rows, [
            "C1-GATE-AUTHORITY\ttools-config/scripts/gate/assurance.py",
        ])

    def test_blank_lines_and_whitespace_are_not_paths(self):
        status, rows = self._run(["\n", "\r\n", "  \n", "README.md\n"])
        self.assertEqual(status, 0)
        self.assertEqual(rows, [])

    def test_only_the_line_ending_is_cut_from_a_path(self):
        """A trailing space is part of the name: ``notes.md `` does not end in ``.md``,
        so the rule's suffix exemption does not apply to it."""
        for line in ("infra/notes.md \n", "infra/notes.md \r\n", "infra/notes.md "):
            with self.subTest(line=line):
                status, rows = self._run([line])
                self.assertEqual(status, 0)
                self.assertEqual(rows, ["C1-AUTOMATION-RUNTIME\tinfra/notes.md "])

    def test_every_matching_rule_is_printed_for_one_path(self):
        status, rows = self._run(["shared/scripts/gate/ci.py\n"])
        self.assertEqual(status, 0)
        self.assertTrue(rows)
        for row in rows:
            rule, path = row.split("\t")
            self.assertTrue(rule.startswith("C1-"))
            self.assertEqual(path, "shared/scripts/gate/ci.py")


if __name__ == "__main__":
    unittest.main()
