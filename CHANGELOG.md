# Changelog

## [0.21.0](https://github.com/mikomiel/merge-guard/compare/v0.20.0...v0.21.0) (2026-12-26)


### Features

* add the queue state format and a command that shows it ([#247](https://github.com/mikomiel/merge-guard/issues/247)) ([d4bda70](https://github.com/mikomiel/merge-guard/commit/d4bda7013a805bbbe73f2583ed1edd7ee6508acc)), refs [#99](https://github.com/mikomiel/merge-guard/issues/99)
* lock and write the queue state, and unpark a pull request ([#249](https://github.com/mikomiel/merge-guard/issues/249)) ([52e5431](https://github.com/mikomiel/merge-guard/commit/52e543161652b3ece91381d7dad34e60b604df08)), refs [#99](https://github.com/mikomiel/merge-guard/issues/99)
* read the priorities, holds and order of a merge queue ([#250](https://github.com/mikomiel/merge-guard/issues/250)) ([da3d69c](https://github.com/mikomiel/merge-guard/commit/da3d69c530ca647359abab91029aeff70b35fd29)), refs [#99](https://github.com/mikomiel/merge-guard/issues/99)
* say what the CI evidence of a pull request permits ([#251](https://github.com/mikomiel/merge-guard/issues/251)) ([6b82270](https://github.com/mikomiel/merge-guard/commit/6b822704ade9990547ed49fa7c6bbf7b142ffeaf)), refs [#99](https://github.com/mikomiel/merge-guard/issues/99)
* say why a merge queue parks a pull request and what ends it ([#252](https://github.com/mikomiel/merge-guard/issues/252)) ([3a153f6](https://github.com/mikomiel/merge-guard/commit/3a153f6040b5dd6323efcd71642886ef2286440d)), refs [#99](https://github.com/mikomiel/merge-guard/issues/99)


### Bug Fixes

* **cli:** accept policy files starting with a UTF-8 BOM ([#211](https://github.com/mikomiel/merge-guard/issues/211)) ([222aa53](https://github.com/mikomiel/merge-guard/commit/222aa536065a3cdd2c1b072153960ac85dc28a5e)), refs [#204](https://github.com/mikomiel/merge-guard/issues/204)

## [0.20.0](https://github.com/mikomiel/merge-guard/compare/v0.19.0...v0.20.0) (2026-12-26)


### Features

* let other repositories call the fork scan ([#242](https://github.com/mikomiel/merge-guard/issues/242)) ([edf42b2](https://github.com/mikomiel/merge-guard/commit/edf42b2799017a13e1487cf38673111fe2e4891a)), refs [#237](https://github.com/mikomiel/merge-guard/issues/237)
* review the dependencies of pull requests from forks before their CI is approved ([#238](https://github.com/mikomiel/merge-guard/issues/238)) ([1324d13](https://github.com/mikomiel/merge-guard/commit/1324d132d5f6a9f73b2929aef06bd24ee08b9e72)), refs [#237](https://github.com/mikomiel/merge-guard/issues/237)
* run CodeQL on fork pull requests before their CI is approved ([#241](https://github.com/mikomiel/merge-guard/issues/241)) ([d4d7bbe](https://github.com/mikomiel/merge-guard/commit/d4d7bbe16657a00d33e11470753282cedf67eaf0)), refs [#237](https://github.com/mikomiel/merge-guard/issues/237)
* scan the new commits of a fork pull request for secrets ([#240](https://github.com/mikomiel/merge-guard/issues/240)) ([055495d](https://github.com/mikomiel/merge-guard/commit/055495dd87a42bcb70810a3dabee86e81c005523)), refs [#237](https://github.com/mikomiel/merge-guard/issues/237)


### Bug Fixes

* **cli:** fail cleanly with Python 3.11+ message on older Python ([#214](https://github.com/mikomiel/merge-guard/issues/214)) ([44144c5](https://github.com/mikomiel/merge-guard/commit/44144c5d6e7e3019765eb76f86155cd6e76c0039)), refs [#201](https://github.com/mikomiel/merge-guard/issues/201)
* **cli:** report failing trusted_context check label on --apply refusal ([#233](https://github.com/mikomiel/merge-guard/issues/233)) ([0779cd9](https://github.com/mikomiel/merge-guard/commit/0779cd9e29c686128ddae23adc0d263a4eb3aaf3)), refs [#221](https://github.com/mikomiel/merge-guard/issues/221)
* **evidence:** reject boolean run IDs and filter foreign run_id rows ([#232](https://github.com/mikomiel/merge-guard/issues/232)) ([9f726f3](https://github.com/mikomiel/merge-guard/commit/9f726f3941cbcb5ea6b8919f768f4ec0d3f709b7))
* judge only the CodeQL findings that touch a changed line ([#243](https://github.com/mikomiel/merge-guard/issues/243)) ([3400652](https://github.com/mikomiel/merge-guard/commit/3400652be854df7299eec13d2e941753c858d34c)), refs [#237](https://github.com/mikomiel/merge-guard/issues/237)

## [0.19.0](https://github.com/mikomiel/merge-guard/compare/v0.18.0...v0.19.0) (2026-12-26)


### ⚠ BREAKING CHANGES

* the gate no longer merges an approved pull request from a fork. A person merges it. A forge adapter of your own must return head.repo.full_name in the record of a pull request.

### Features

* **actions:** add go-check and release-go ([#235](https://github.com/mikomiel/merge-guard/issues/235)) ([3e031d4](https://github.com/mikomiel/merge-guard/commit/3e031d464fdf07864b9c9b696ad8a18d9330d5d3))
* leave pull requests from forks for a person to merge ([#219](https://github.com/mikomiel/merge-guard/issues/219)) ([10c8cd4](https://github.com/mikomiel/merge-guard/commit/10c8cd49771f6257f324ecd17c0e9cec2a6981bf))
* **operations:** define how a merge executor reaches the gate ([#199](https://github.com/mikomiel/merge-guard/issues/199)) ([7611e84](https://github.com/mikomiel/merge-guard/commit/7611e8478e712acc19ea8400b7ee8055ea0a6276))


### Bug Fixes

* **cli:** escape unencodable characters in text output ([#212](https://github.com/mikomiel/merge-guard/issues/212)) ([4c55d66](https://github.com/mikomiel/merge-guard/commit/4c55d66add915fccc5666da9d8e2eefd9f33833f)), refs [#203](https://github.com/mikomiel/merge-guard/issues/203)
* **release:** write the manifest with LF line endings on Windows ([#236](https://github.com/mikomiel/merge-guard/issues/236)) ([91ae5bc](https://github.com/mikomiel/merge-guard/commit/91ae5bca74e476327b7390dfea1a2b07e0eb5418))

## [0.18.0](https://github.com/mikomiel/merge-guard/compare/v0.17.0...v0.18.0) (2026-12-25)


### Features

* **ci:** apply the rules of blob-config to commit metadata too ([#198](https://github.com/mikomiel/merge-guard/issues/198)) ([b15b350](https://github.com/mikomiel/merge-guard/commit/b15b35005f187e78a0d3b58873bc6f0dc402ffb2))


### Bug Fixes

* **scan:** report an unreadable private rules file as a setup error ([#196](https://github.com/mikomiel/merge-guard/issues/196)) ([707d118](https://github.com/mikomiel/merge-guard/commit/707d1186d2167b2e4ad75cdc3e4c45277ad9077d))

## [0.17.0](https://github.com/mikomiel/merge-guard/compare/v0.16.0...v0.17.0) (2026-12-25)


### Features

* check identifiers without a copy of the script ([#193](https://github.com/mikomiel/merge-guard/issues/193)) ([57fa243](https://github.com/mikomiel/merge-guard/commit/57fa243614982178f3afd98c35e7cd05724213f2))

## [0.16.0](https://github.com/mikomiel/merge-guard/compare/v0.15.0...v0.16.0) (2026-12-24)


### ⚠ BREAKING CHANGES

* **policy:** an approval of an earlier head with an identical patch does not count, and `carry_unchanged_diff` is `false` when the policy leaves it out.

### Features

* **policy:** stop keeping an approval for an identical patch ([#189](https://github.com/mikomiel/merge-guard/issues/189)) ([c5f65aa](https://github.com/mikomiel/merge-guard/commit/c5f65aad359450cdcf0eb403fcfd8accdd1ed255))

## [0.15.0](https://github.com/mikomiel/merge-guard/compare/v0.14.0...v0.15.0) (2026-12-24)


### Features

* let doctor report a workflow that keeps failing ([#187](https://github.com/mikomiel/merge-guard/issues/187)) ([462d345](https://github.com/mikomiel/merge-guard/commit/462d345477bfc63afbf97683b9e01d5202831e9e))
* name linked issues that a merge can leave open ([#184](https://github.com/mikomiel/merge-guard/issues/184)) ([1a1c4ca](https://github.com/mikomiel/merge-guard/commit/1a1c4caaaa07a812ceaa33722a1ade3a8ac5c698))
* prove from the commits what a review and a CI run cover ([#185](https://github.com/mikomiel/merge-guard/issues/185)) ([0461c9d](https://github.com/mikomiel/merge-guard/commit/0461c9dbffdfe6127ba593ef1394fcdb7b9d4a0d))
* say what a CI evidence record permits ([#183](https://github.com/mikomiel/merge-guard/issues/183)) ([19efece](https://github.com/mikomiel/merge-guard/commit/19efece0ac7a00c86ab7a0a06377b0bd645f4c35))

## [0.14.0](https://github.com/mikomiel/merge-guard/compare/v0.13.0...v0.14.0) (2026-12-24)


### Features

* choose the CI run to judge and explain its evidence ([#178](https://github.com/mikomiel/merge-guard/issues/178)) ([e857f70](https://github.com/mikomiel/merge-guard/commit/e857f70d2e97e4256e66566a8825d7c6bd195b4f))

## [0.13.0](https://github.com/mikomiel/merge-guard/compare/v0.12.0...v0.13.0) (2026-12-23)


### Features

* **explain:** name the checks that block ([#172](https://github.com/mikomiel/merge-guard/issues/172)) ([8ffbd34](https://github.com/mikomiel/merge-guard/commit/8ffbd348431cd86c84e48bee362bf58325bd39b2)), refs [#171](https://github.com/mikomiel/merge-guard/issues/171)

## [0.12.0](https://github.com/mikomiel/merge-guard/compare/v0.11.0...v0.12.0) (2026-12-23)


### Features

* **doctor:** check the merge method of the policy ([#170](https://github.com/mikomiel/merge-guard/issues/170)) ([e476de3](https://github.com/mikomiel/merge-guard/commit/e476de3751194ae9484bcd22ae69e9d3a36f2b46)), refs [#167](https://github.com/mikomiel/merge-guard/issues/167)
* **policy:** let a repository choose a merge commit ([#168](https://github.com/mikomiel/merge-guard/issues/168)) ([340d157](https://github.com/mikomiel/merge-guard/commit/340d15778f02aca19b4871797ea3134fa45013de)), refs [#167](https://github.com/mikomiel/merge-guard/issues/167)

## [0.11.0](https://github.com/mikomiel/merge-guard/compare/v0.10.0...v0.11.0) (2026-12-23)


### Features

* **action:** write the result of a run to the job summary ([#163](https://github.com/mikomiel/merge-guard/issues/163)) ([173107c](https://github.com/mikomiel/merge-guard/commit/173107c55b88ca9ef6d835244678a8a1b097c278)), refs [#154](https://github.com/mikomiel/merge-guard/issues/154)
* **doctor:** check merge methods and bypass lists of rulesets ([#161](https://github.com/mikomiel/merge-guard/issues/161)) ([121378d](https://github.com/mikomiel/merge-guard/commit/121378d3a6340735e4fa6e618c18a78efee9daf9)), refs [#155](https://github.com/mikomiel/merge-guard/issues/155)
* name the cause and the next step in each refusal ([#160](https://github.com/mikomiel/merge-guard/issues/160)) ([7ca242c](https://github.com/mikomiel/merge-guard/commit/7ca242c0e65fbea411803278b8ef722b48fa4264)), refs [#154](https://github.com/mikomiel/merge-guard/issues/154)


### Bug Fixes

* **merge:** check the base branch just before and after a merge ([#156](https://github.com/mikomiel/merge-guard/issues/156)) ([31f433e](https://github.com/mikomiel/merge-guard/commit/31f433e0c8c4d9197df8b04ea2e7c05d1511a6b4))
* read a paged Forgejo timeline and prove it complete ([#157](https://github.com/mikomiel/merge-guard/issues/157)) ([989996d](https://github.com/mikomiel/merge-guard/commit/989996dd6bc965ddbd696e7d497734c0fe38d003)), refs [#146](https://github.com/mikomiel/merge-guard/issues/146)
* refuse malformed forge answers with a documented code ([#159](https://github.com/mikomiel/merge-guard/issues/159)) ([e050823](https://github.com/mikomiel/merge-guard/commit/e050823a78877208348fd8df3bf556f8443cae8b))

## [0.10.0](https://github.com/mikomiel/merge-guard/compare/v0.9.0...v0.10.0) (2026-12-23)


### Features

* **release:** accept a wheel for each platform on PyPI ([#151](https://github.com/mikomiel/merge-guard/issues/151)) ([993ac53](https://github.com/mikomiel/merge-guard/commit/993ac531f8c763ddd0659d9c0b8ae88a03fb5be8))

## [0.9.0](https://github.com/mikomiel/merge-guard/compare/v0.8.0...v0.9.0) (2026-12-23)


### Features

* **doctor:** check name, squash merging and protection bypass ([#145](https://github.com/mikomiel/merge-guard/issues/145)) ([aefed94](https://github.com/mikomiel/merge-guard/commit/aefed949288503202c1d917d04a725b97ca2c0aa))


### Bug Fixes

* **actions:** refuse two release artifacts with the same file name ([#141](https://github.com/mikomiel/merge-guard/issues/141)) ([5b2ece0](https://github.com/mikomiel/merge-guard/commit/5b2ece0388e72377a050e359971b75a703ee1a25))
* **classifier:** read and write paths as UTF-8 bytes in every locale ([#142](https://github.com/mikomiel/merge-guard/issues/142)) ([d9349d5](https://github.com/mikomiel/merge-guard/commit/d9349d5550f475086192540afab4bdde3c225f83))
* **github:** keep long lists and managed-user logins readable ([#144](https://github.com/mikomiel/merge-guard/issues/144)) ([8fc6540](https://github.com/mikomiel/merge-guard/commit/8fc6540b4741619906f2744b19e6917fc7f23fa8))
* **policy:** count an approval only after the last base change ([#139](https://github.com/mikomiel/merge-guard/issues/139)) ([5f77f1d](https://github.com/mikomiel/merge-guard/commit/5f77f1d53ec58d4937ad69b34d7248438c346c91))
* **policy:** count every job of one name in a workflow run ([#143](https://github.com/mikomiel/merge-guard/issues/143)) ([0a74e6a](https://github.com/mikomiel/merge-guard/commit/0a74e6a5bda05a374835d650f3b792c1b4c436ec))

## [0.8.0](https://github.com/mikomiel/merge-guard/compare/v0.7.0...v0.8.0) (2026-12-22)


### ⚠ BREAKING CHANGES

* **cli:** a refusal now prints a JSON object on stdout, so a caller that takes an empty stdout as a refusal must read the exit code.
* **engine:** the text of a squash commit no longer comes from the repository settings or from the messages of the commits on the branch. Write each footer that the commit needs in the description of the pull request. Co-author lines are left out.

### Features

* **cli:** check the repository settings that the gate needs ([#128](https://github.com/mikomiel/merge-guard/issues/128)) ([59a3bc4](https://github.com/mikomiel/merge-guard/commit/59a3bc425b8817059324b1de86a9f5bf3102619d)), refs [#101](https://github.com/mikomiel/merge-guard/issues/101)
* **cli:** print a JSON object for each refusal ([#134](https://github.com/mikomiel/merge-guard/issues/134)) ([e1326be](https://github.com/mikomiel/merge-guard/commit/e1326be5c810dbaa4eaff0ad995ebc960b308ec3)), refs [#101](https://github.com/mikomiel/merge-guard/issues/101)
* **doctor:** check the workflows and the pins of the action ([#132](https://github.com/mikomiel/merge-guard/issues/132)) ([c3c94c8](https://github.com/mikomiel/merge-guard/commit/c3c94c84115046de70f455fac18ae725b315775b)), refs [#101](https://github.com/mikomiel/merge-guard/issues/101)
* **engine:** write the squash commit from the pull request ([#133](https://github.com/mikomiel/merge-guard/issues/133)) ([04c63de](https://github.com/mikomiel/merge-guard/commit/04c63de8b5eabc047683037c0e512c7b789beeb8)), refs [#130](https://github.com/mikomiel/merge-guard/issues/130)
* **merge:** decide every open pull request in a dry run ([#135](https://github.com/mikomiel/merge-guard/issues/135)) ([9f42740](https://github.com/mikomiel/merge-guard/commit/9f42740c7889f4392d4d8dccb022c0966999839c)), refs [#101](https://github.com/mikomiel/merge-guard/issues/101)


### Bug Fixes

* **engine:** check the number in a pull request answer ([#129](https://github.com/mikomiel/merge-guard/issues/129)) ([c8719e7](https://github.com/mikomiel/merge-guard/commit/c8719e7906ee72088e9d4bb5483601a702425ff8))

## [0.7.0](https://github.com/mikomiel/merge-guard/compare/v0.6.0...v0.7.0) (2026-12-22)


### Features

* **cli:** explain why a pull request does not merge ([#127](https://github.com/mikomiel/merge-guard/issues/127)) ([b1f4f9b](https://github.com/mikomiel/merge-guard/commit/b1f4f9b633dd7a4b2166a33a41cdd203d496deac)), refs [#101](https://github.com/mikomiel/merge-guard/issues/101)
* **cli:** show which pull requests could land as one batch ([#122](https://github.com/mikomiel/merge-guard/issues/122)) ([d69b295](https://github.com/mikomiel/merge-guard/commit/d69b2958c0aa1371d97ae88bc3ae95bd8c00fbd9)), refs [#102](https://github.com/mikomiel/merge-guard/issues/102)

## [0.6.0](https://github.com/mikomiel/merge-guard/compare/v0.5.0...v0.6.0) (2026-12-22)


### ⚠ BREAKING CHANGES

* **actions:** `release-finalize` refuses a `files` value that is not exactly `true` or `false`. A value such as `True` was accepted before. Write `"true"` or `"false"`.
* **ci:** the reusable public-content workflow also scans file names and the name, tagger and message of every fetched tag, and passes the tag data to identifier-script. Before you raise the pin, check the file names in your history and your existing tags with your own rules.
* a policy file whose [paths].ordinary holds a `*` before a trailing `/**`, for example `docs/*/**`, is refused with policy_ordinary_paths_invalid, exit 2. Name each directory instead.
* **classifier:** a quoted path and a rule file with a never-matching entry were accepted before and are refused now.
* **policy:** a policy file whose [paths].ordinary holds `**` anywhere but as a trailing `/**` is refused with policy_ordinary_paths_invalid, exit 2. Write `DIR/**` for everything under DIR, or `*` for a part of one path segment.

### Features

* **batch:** plan a batch of pull requests and prove its tree ([#114](https://github.com/mikomiel/merge-guard/issues/114)) ([e91b85d](https://github.com/mikomiel/merge-guard/commit/e91b85ddcce9dea61fcc8cd9e663cf880de39975)), closes [#102](https://github.com/mikomiel/merge-guard/issues/102)
* **engine:** say why a request failed and why a pull request is not clean ([#119](https://github.com/mikomiel/merge-guard/issues/119)) ([6e77bc3](https://github.com/mikomiel/merge-guard/commit/6e77bc3592c57d8d7c1f6ed567eba385f42a0694)), closes [#100](https://github.com/mikomiel/merge-guard/issues/100)


### Bug Fixes

* **actions:** refuse a taken image tag, an unknown `files` value and an unknown uv ([#111](https://github.com/mikomiel/merge-guard/issues/111)) ([bbea92c](https://github.com/mikomiel/merge-guard/commit/bbea92c03ab4e22ab130ab81657db98041db6373))
* **actions:** upload the Python package before its code runs ([#109](https://github.com/mikomiel/merge-guard/issues/109)) ([0709ff3](https://github.com/mikomiel/merge-guard/commit/0709ff326cdcf46f2bc342fea2a07fcb2a79bf8e))
* **ci:** make content scans independent of input shape and checkout settings ([#104](https://github.com/mikomiel/merge-guard/issues/104)) ([2f5054a](https://github.com/mikomiel/merge-guard/commit/2f5054a8314e77656ba7321b0cd351b7342db31f))
* **ci:** scan tag names, tag messages and file names with one shared script ([#115](https://github.com/mikomiel/merge-guard/issues/115)) ([08f166e](https://github.com/mikomiel/merge-guard/commit/08f166e9c1b3164907d3a2463089a86d6c04aa43))
* **classifier:** refuse input the rules cannot read ([#106](https://github.com/mikomiel/merge-guard/issues/106)) ([67d5c52](https://github.com/mikomiel/merge-guard/commit/67d5c5212cc3f4e2153ca96a9fa5a1733c3e0e69))
* **engine:** keep a pull request failure on that pull request ([#108](https://github.com/mikomiel/merge-guard/issues/108)) ([cd218c0](https://github.com/mikomiel/merge-guard/commit/cd218c0d4715000f46bf9f4dca281b25063b8b9c))
* **engine:** merge the oldest pull request first and report every merge ([#113](https://github.com/mikomiel/merge-guard/issues/113)) ([db583c5](https://github.com/mikomiel/merge-guard/commit/db583c594869d8bff7d556be05359376006c5493)), closes [#100](https://github.com/mikomiel/merge-guard/issues/100)
* evaluate same-named checks of different workflows separately ([#116](https://github.com/mikomiel/merge-guard/issues/116)) ([2f4059e](https://github.com/mikomiel/merge-guard/commit/2f4059e1de801322ee00f66ac54bb84abc4dbbfc))
* **policy:** refuse an ordinary path pattern with an unsupported `**` ([#105](https://github.com/mikomiel/merge-guard/issues/105)) ([fe18165](https://github.com/mikomiel/merge-guard/commit/fe18165c9eb58ff84705ed6ce191b42788239732))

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
