# Changelog

## [0.5.0](https://github.com/mikomiel/merge-guard/compare/v0.4.0...v0.5.0) (2026-12-22)


### ⚠ BREAKING CHANGES

* **policy:** the frozen policy schema accepts a new field. Upgrade the pinned engine before writing the key in a consumer.
* **merge:** accept one App request for an exact base and head ([#86](https://github.com/mikomiel/merge-guard/issues/86))
* **classifier:** a call that gives no rule set is refused (exit 2 on the command line, RulesRequired in process) instead of being classified against the old built-in layout. A caller that passes the vendored scripts/reference-rules.toml explicitly gets the example layout's classes. The rule ids C1-ANSIBLE-RUNTIME and C1-NETWORK-PVE are C1-AUTOMATION-RUNTIME and C1-NETWORK-HYPERVISOR in the example. To keep the old result, land a copy of the v0.4.0 reference-rules.toml outside the vendor root before the bump and pass it with --rules FILE or rules=.

### Features

* **actions:** check a release tag and publish its draft ([#94](https://github.com/mikomiel/merge-guard/issues/94)) ([a010588](https://github.com/mikomiel/merge-guard/commit/a01058819685d9785692920439968f67d3ec4ddc)), closes [#92](https://github.com/mikomiel/merge-guard/issues/92)
* **actions:** publish an attested image for a release ([#95](https://github.com/mikomiel/merge-guard/issues/95)) ([7330633](https://github.com/mikomiel/merge-guard/commit/73306332a570ca97a547014ea3cfb29435e7c1e0)), closes [#92](https://github.com/mikomiel/merge-guard/issues/92)
* **actions:** release a Python package and the files of a run ([#96](https://github.com/mikomiel/merge-guard/issues/96)) ([c87e1ff](https://github.com/mikomiel/merge-guard/commit/c87e1ff4d652801907d5edacd95e902907d18604)), closes [#92](https://github.com/mikomiel/merge-guard/issues/92)
* **ci:** share read-only public content and dependency checks ([#90](https://github.com/mikomiel/merge-guard/issues/90)) ([4426a3c](https://github.com/mikomiel/merge-guard/commit/4426a3c2432c921b988627558fd52873ac927329))
* **merge:** accept one App request for an exact base and head ([#86](https://github.com/mikomiel/merge-guard/issues/86)) ([0d50e3c](https://github.com/mikomiel/merge-guard/commit/0d50e3c6952a13e235262049c573b2bb09ac7dca))
* **policy:** support approval by the configured GitHub App only ([#91](https://github.com/mikomiel/merge-guard/issues/91)) ([964bf52](https://github.com/mikomiel/merge-guard/commit/964bf52c2176587ad8f1dacbb8374151e610cb2a))


### Bug Fixes

* **ci:** wake the trusted publisher from the review relay ([#89](https://github.com/mikomiel/merge-guard/issues/89)) ([ebcbb1c](https://github.com/mikomiel/merge-guard/commit/ebcbb1cbb53f7cffa27d5fe02c5eb716635dcfc7)), closes [#87](https://github.com/mikomiel/merge-guard/issues/87)
* **classifier:** require a rule set and ship an example layout ([#79](https://github.com/mikomiel/merge-guard/issues/79)) ([cd7b34f](https://github.com/mikomiel/merge-guard/commit/cd7b34f8a6885cce515f866acbe55a05704197dd))

## [0.4.0](https://github.com/mikomiel/merge-guard/compare/v0.3.0...v0.4.0) (2026-11-18)


### Features

* **review:** require an unedited Reviewed-Head line on approvals ([#70](https://github.com/mikomiel/merge-guard/issues/70)) ([eb923c9](https://github.com/mikomiel/merge-guard/commit/eb923c9caaeae404c3449eae7ddbe929222bec24))

## [0.3.0](https://github.com/mikomiel/merge-guard/compare/v0.2.1...v0.3.0) (2026-11-17)


### Features

* **release:** cover the merge_guard package in the release closure ([#67](https://github.com/mikomiel/merge-guard/issues/67)) ([2a92e75](https://github.com/mikomiel/merge-guard/commit/2a92e75a54a22f876cd1c6ca3dc44040c8b5ff44))

## [0.2.1](https://github.com/mikomiel/merge-guard/compare/v0.2.0...v0.2.1) (2026-11-16)


### Bug Fixes

* **engine:** close the issues the forge says a merge closes ([#63](https://github.com/mikomiel/merge-guard/issues/63)) ([699dbac](https://github.com/mikomiel/merge-guard/commit/699dbacc4964f8c603e0b32f5c3a4498c3079aed)), closes [#62](https://github.com/mikomiel/merge-guard/issues/62)

## [0.2.0](https://github.com/mikomiel/merge-guard/compare/v0.1.0...v0.2.0) (2026-11-16)


### ⚠ BREAKING CHANGES

* **forge:** a CLI run whose policy names no forge now exits 2 with policy_forge_missing; add repository.forge = "github" or pass --forge.

### Features

* **action:** publish whether a merge run landed a pull request ([#44](https://github.com/mikomiel/merge-guard/issues/44)) ([f9cf588](https://github.com/mikomiel/merge-guard/commit/f9cf58894bfcf417a39af5fd88b1ff349072d9b5)), closes [#43](https://github.com/mikomiel/merge-guard/issues/43)
* **classifier:** read the rules from a validated data file ([#11](https://github.com/mikomiel/merge-guard/issues/11)) ([#40](https://github.com/mikomiel/merge-guard/issues/40)) ([1b1a5d1](https://github.com/mikomiel/merge-guard/commit/1b1a5d1ee8d62dde02902033860d6d31c639ddc5))
* **forge:** put the forge behind one port with GitHub and Forgejo adapters ([#34](https://github.com/mikomiel/merge-guard/issues/34)) ([#47](https://github.com/mikomiel/merge-guard/issues/47)) ([71647ea](https://github.com/mikomiel/merge-guard/commit/71647ea18867baba7638ce195f339aa005f490d3))


### Bug Fixes

* **action:** pass inputs through the environment, not the shell source ([#42](https://github.com/mikomiel/merge-guard/issues/42)) ([3c863f1](https://github.com/mikomiel/merge-guard/commit/3c863f161db13cf91e8135279ce175a37f175444))
* name a required check that has no run ([#14](https://github.com/mikomiel/merge-guard/issues/14)) ([#39](https://github.com/mikomiel/merge-guard/issues/39)) ([d623857](https://github.com/mikomiel/merge-guard/commit/d623857b0fe6be5d312f97560c0eac98c0d0880d))

## [0.1.0](https://github.com/mikomiel/merge-guard/compare/v0.0.2...v0.1.0) (2026-11-14)


### Features

* package the engine and freeze the command line ([#30](https://github.com/mikomiel/merge-guard/issues/30)) ([ed13382](https://github.com/mikomiel/merge-guard/commit/ed1338274a280aa95ca515474a54597d8adc5943))
* **release:** adopt Release Please for the version, changelog and tag ([#32](https://github.com/mikomiel/merge-guard/issues/32)) ([c650ce3](https://github.com/mikomiel/merge-guard/commit/c650ce37c7b6e58709d0bfe0fe7bffce8b7bdc56))
* **release:** own the closure in a checked manifest ([#31](https://github.com/mikomiel/merge-guard/issues/31)) ([b0bb53b](https://github.com/mikomiel/merge-guard/commit/b0bb53bc624615e412db6c49c35a4f4951895929))
