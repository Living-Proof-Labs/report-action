#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Pull saved runs, then assemble straight into the caller's output.
#
# Reporter 3.3.0 writes an empty .nojekyll. It replaces an output that is
# missing, empty, only a regular .nojekyll, or a conforming previous assemble.
# A directory that holds a stray file is refused by that command and left
# unchanged. An empty output string, a file, and a symlink are refused here,
# before assemble runs.
set -euo pipefail

mode="${1:?usage: run.sh pull|assemble}"
tmp="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
results_dir="$tmp/livingproof-report-results"

case "$mode" in
  pull)
    workflow="${INPUT_WORKFLOW:-}"
    prefix="${INPUT_PREFIX:-}"
    if [[ -n "${GITHUB_REPOSITORY:-}" && "${INPUT_TARGET:-}" == "${GITHUB_REPOSITORY}" ]]; then
      if [[ -z "$workflow" && "${GITHUB_WORKFLOW_REF:-}" == */.github/workflows/* ]]; then
        workflow_ref_path="${GITHUB_WORKFLOW_REF%%@*}"
        workflow="${workflow_ref_path##*/}"
      fi
      if [[ -z "$prefix" && -n "$workflow" ]]; then
        prefix="livingproof-results-"
      fi
    fi
    install_specs=()
    if [[ -n "${INPUT_RESULTS_GITHUB_ACTIONS_VERSION:-}" ]]; then
      install_specs+=("livingproof-results-github-actions=$INPUT_RESULTS_GITHUB_ACTIONS_VERSION")
    fi
    if [[ -n "${INPUT_REPORTER_VERSION:-}" ]]; then
      install_specs+=("livingproof-reporter=$INPUT_REPORTER_VERSION")
    fi
    if [[ -n "${INPUT_RESULTS_VERSION:-}" ]]; then
      install_specs+=("livingproof-results=$INPUT_RESULTS_VERSION")
    fi
    if [[ -n "${INPUT_PACKAGES:-}" ]]; then
      IFS=$' \t\r\n' read -r -d '' -a extra_packages <<<"$INPUT_PACKAGES" || true
      for pkg_spec in "${extra_packages[@]+"${extra_packages[@]}"}"; do
        if [[ -n "$pkg_spec" ]]; then
          if [[ "$pkg_spec" == -* || "$pkg_spec" != ?*=?* ]]; then
            printf 'package spec must be NAME=VERSION: %s\n' "$pkg_spec" >&2
            exit 1
          fi
          install_specs+=("$pkg_spec")
        fi
      done
    fi
    if [[ ${#install_specs[@]} -gt 0 ]]; then
      livingproof install "${install_specs[@]}"
    fi
    args=(results-github-actions load "$INPUT_TARGET")
    if [[ -n "$workflow" ]]; then
      args+=(--workflow "$workflow")
    fi
    if [[ -n "$prefix" ]]; then
      args+=(--prefix "$prefix")
    fi
    if [[ -n "${INPUT_LIMIT:-}" ]]; then
      args+=(--limit "$INPUT_LIMIT")
    fi
    args+=(--output "$results_dir")
    livingproof "${args[@]}"
    ;;
  assemble)
    if [[ -z "${INPUT_OUTPUT}" ]]; then
      printf 'output is empty\n' >&2
      exit 1
    fi
    if [[ -L "$INPUT_OUTPUT" ]]; then
      printf 'output %s is a symlink\n' "$INPUT_OUTPUT" >&2
      exit 1
    fi
    if [[ -e "$INPUT_OUTPUT" && ! -d "$INPUT_OUTPUT" ]]; then
      printf 'output %s is a file\n' "$INPUT_OUTPUT" >&2
      exit 1
    fi
    livingproof report assemble --results-dir "$results_dir" --output "$INPUT_OUTPUT"
    ;;
  container)
    resolved_image="${INPUT_IMAGE}"
    if [[ -n "${INPUT_IMAGE_VERSION:-}" ]]; then
      resolved_image="${resolved_image}:${INPUT_IMAGE_VERSION}"
    fi
    action_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    output_dir="$(dirname "$INPUT_OUTPUT")"
    mkdir -p "$output_dir"
    docker_args=(
      run --rm
      --entrypoint bash
      -v "${tmp}:${tmp}"
      -v "${action_dir}:/action:ro"
      -e "RUNNER_TEMP=${tmp}"
      -e "GH_TOKEN=${GH_TOKEN:-}"
      -e "GITHUB_REPOSITORY=${GITHUB_REPOSITORY:-}"
      -e "GITHUB_WORKFLOW_REF=${GITHUB_WORKFLOW_REF:-}"
      -e "INPUT_TARGET=${INPUT_TARGET:-}"
      -e "INPUT_WORKFLOW=${INPUT_WORKFLOW:-}"
      -e "INPUT_PREFIX=${INPUT_PREFIX:-}"
      -e "INPUT_LIMIT=${INPUT_LIMIT:-}"
      -e "INPUT_RESULTS_GITHUB_ACTIONS_VERSION=${INPUT_RESULTS_GITHUB_ACTIONS_VERSION:-}"
      -e "INPUT_REPORTER_VERSION=${INPUT_REPORTER_VERSION:-}"
      -e "INPUT_RESULTS_VERSION=${INPUT_RESULTS_VERSION:-}"
      -e "INPUT_PACKAGES=${INPUT_PACKAGES:-}"
      -e "INPUT_OUTPUT=${INPUT_OUTPUT}"
    )
    if [[ "$output_dir" != "$tmp"* ]]; then
      docker_args+=(-v "${output_dir}:${output_dir}")
    fi
    host_uid="$(id -u)"
    host_gid="$(id -g)"
    docker "${docker_args[@]}" "$resolved_image" -c "bash /action/run.sh pull && bash /action/run.sh assemble && chown -R ${host_uid}:${host_gid} \"${INPUT_OUTPUT}\" \"${results_dir}\""
    ;;
  *)
    printf 'usage: run.sh pull|assemble|container\n' >&2
    exit 2
    ;;
esac
