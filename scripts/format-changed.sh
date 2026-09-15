#!/usr/bin/env bash
# Formats only the Python files that are currently changed (staged, unstaged, or new
# untracked), using `ruff format` on just those files instead of formatting the
# entire project.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

mapfile -t files < <(
  {
    git diff --name-only --diff-filter=ACMR HEAD -- '*.py'
    git ls-files --others --exclude-standard -- '*.py'
  } | sort -u
)

if [ ${#files[@]} -eq 0 ]; then
  echo "No changed Python files to format."
  exit 0
fi

printf 'Formatting %d changed Python file(s):\n' "${#files[@]}"
printf '  %s\n' "${files[@]}"

uv run ruff format "${files[@]}"
