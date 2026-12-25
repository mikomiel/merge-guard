<!-- The title becomes the commit subject. Use Conventional Commits, for example
"fix: report an unreadable rules file". Guide: CONTRIBUTING.md -->

## Summary

<!-- What changed and why. -->

## Linked issue

<!-- Closes # -->

## Checks run

<!-- Tick what you ran. Say why if you skipped one. -->

- [ ] `python3 scripts/check_estate_identifiers.py`
- [ ] `python3 scripts/release_manifest.py check`
- [ ] `ruff check .`
- [ ] `python -m pytest -q`
- [ ] `bash scripts/scan_public_content.sh` (optional here; CI runs it)

## Checklist

- [ ] I understand the change, also when an AI tool wrote it.
- [ ] One change, without unrelated refactors.
- [ ] Tests added or updated for behaviour changes.
- [ ] `release-manifest.json` refreshed, if a file in it changed.
- [ ] No credentials, private addresses or deployment details.
- [ ] The branch is up to date with `main`, and "Allow edits by maintainers" is on.
