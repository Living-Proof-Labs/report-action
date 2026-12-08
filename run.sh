#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Pull saved runs, then assemble into a fresh directory and publish a copy.
#
# Reporter 3.2.0 refuses an --output that is not empty and is not a conforming
# previous assemble. A publish folder that already holds an assemble plus an
# empty .nojekyll is refused (livingproof-reporter pull request 17). Pull
# request 23 (issue 19) is Met and merged: assemble there writes .nojekyll.
# This copy stays until a release that includes that change is out; a follow-up
# drops it then.
#
# Until then, assemble always writes a new empty directory under RUNNER_TEMP.
# The tree is copied into output only when output is missing or empty, and an
# empty .nojekyll is added only there. An output that exists and is not empty
# is refused before assemble or copy, and left unchanged.
set -euo pipefail

mode="${1:?usage: run.sh pull|assemble}"
tmp="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
results_dir="$tmp/livingproof-report-results"

case "$mode" in
  pull)
    args=(results-github-actions load "$INPUT_TARGET")
    if [[ -n "${INPUT_WORKFLOW:-}" ]]; then
      args+=(--workflow "$INPUT_WORKFLOW")
    fi
    if [[ -n "${INPUT_PREFIX:-}" ]]; then
      args+=(--prefix "$INPUT_PREFIX")
    fi
    args+=(--output "$results_dir")
    livingproof "${args[@]}"
    ;;
  assemble)
    if [[ -e "$INPUT_OUTPUT" || -L "$INPUT_OUTPUT" ]]; then
      if [[ -L "$INPUT_OUTPUT" || ! -d "$INPUT_OUTPUT" ]]; then
        printf 'output %s exists and is not empty\n' "$INPUT_OUTPUT" >&2
        exit 1
      fi
      shopt -s nullglob dotglob
      entries=("$INPUT_OUTPUT"/*)
      shopt -u nullglob dotglob
      if (( ${#entries[@]} > 0 )); then
        printf 'output %s exists and is not empty\n' "$INPUT_OUTPUT" >&2
        exit 1
      fi
    fi
    assemble_dir="$(mktemp -d "$tmp/livingproof-assemble.XXXXXX")"
    livingproof report assemble --results-dir "$results_dir" --output "$assemble_dir"
    mkdir -p -- "$INPUT_OUTPUT"
    cp -R -- "$assemble_dir"/. "$INPUT_OUTPUT"/
    : > "$INPUT_OUTPUT/.nojekyll"
    chmod -R u=rwX,go=rX -- "$INPUT_OUTPUT"
    ;;
  *)
    printf 'usage: run.sh pull|assemble\n' >&2
    exit 2
    ;;
esac
