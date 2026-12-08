#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Pull saved runs, then assemble into a fresh directory and publish a copy.
#
# Reporter 3.2.0 refuses an --output that is not empty and is not a conforming
# previous assemble. A publish folder that already holds an assemble plus an
# empty .nojekyll is refused (livingproof-reporter pull request 17). Reporter
# issue 19 may allow .nojekyll later. This script does not depend on either
# behaviour: assemble always writes a new empty directory under RUNNER_TEMP,
# the tree is copied into the caller's publish folder, and .nojekyll is added
# only there. The upload step publishes that folder.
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
    assemble_dir="$(mktemp -d "$tmp/livingproof-assemble.XXXXXX")"
    livingproof report assemble --results-dir "$results_dir" --output "$assemble_dir"
    mkdir -p "$INPUT_OUTPUT"
    cp -a "$assemble_dir"/. "$INPUT_OUTPUT"/
    : > "$INPUT_OUTPUT/.nojekyll"
    ;;
  *)
    printf 'usage: run.sh pull|assemble\n' >&2
    exit 2
    ;;
esac
