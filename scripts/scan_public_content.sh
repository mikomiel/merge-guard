#!/usr/bin/env bash
# Scan what a push publishes: the tree, every reachable blob, commit authors and
# messages, file names, and tag names, taggers and messages. Run it at the root
# of a full clone.
# Usage: scan_public_content.sh [GITLEAKS]
set -euo pipefail

gitleaks="${1:-gitleaks}"
# Gitleaks also reads this path independently of --gitleaks-ignore-path.
if [[ -e .gitleaksignore || -L .gitleaksignore ]]; then
  echo "Checkout .gitleaksignore is unsupported" >&2
  exit 2
fi
tools="$(mktemp -d)"
trap 'rm -rf "$tools"' EXIT
mkdir "$tools/empty"
printf '[extend]\nuseDefault = true\n' > "$tools/default.toml"

# Read the history once. Both blob scans use the same file.
bash scripts/git_history_blobs.sh > "$tools/blobs"
blobs() { cat "$tools/blobs"; }
metadata() {
  git -c core.quotePath=false log HEAD --format='%an %ae %cn %ce%n%B' --name-only --no-renames --diff-merges=first-parent
  git for-each-ref refs/tags --format='%(refname:short) %(taggername) %(taggeremail)%0a%(contents)'
}

# The reusable public-content workflow has the same function, flags and sources.
# It writes fixed text, longer than one Gitleaks read (100 kB), then the stream,
# then a copy without NUL bytes and with a blank line after each line.
scan_text() {
  printf 'text%.0s\n\n' {1..25000}
  tee "$tools/stream"
  printf '\n\n'
  LC_ALL=C tr -d '\0' < "$tools/stream" | LC_ALL=C sed G
}
flags=(--redact --no-banner --ignore-gitleaks-allow --gitleaks-ignore-path "$tools/empty")
config="$tools/default.toml"
"$gitleaks" git "${flags[@]}" --config "$config" --log-opts='--diff-merges=first-parent HEAD' .
blobs | scan_text | "$gitleaks" stdin "${flags[@]}" --config "$config"
metadata | scan_text | "$gitleaks" stdin "${flags[@]}" --config "$config"

python3 scripts/check_estate_identifiers.py
blobs | python3 scripts/check_estate_identifiers.py --stdin
metadata | python3 scripts/check_estate_identifiers.py --stdin
