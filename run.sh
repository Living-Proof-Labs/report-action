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

mode="${1:?usage: run.sh pull|assemble|container}"
tmp="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
results_dir="$tmp/livingproof-report-results"

validate_inputs() {
  local target="${INPUT_TARGET:-}"
  local local_dir="${INPUT_RESULTS_DIR:-}"
  local rebuild_index="${INPUT_REBUILD_INDEX:-}"
  local include_wd="${INPUT_INCLUDE_WORKFLOW_DISPATCH:-}"
  if [[ "$rebuild_index" != "" && "$rebuild_index" != "true" && "$rebuild_index" != "false" ]]; then
    printf 'rebuild-index must be true or false: %s\n' "$rebuild_index" >&2
    exit 1
  fi
  if [[ "$include_wd" != "" && "$include_wd" != "true" && "$include_wd" != "false" ]]; then
    printf 'include-workflow-dispatch must be true or false: %s\n' "$include_wd" >&2
    exit 1
  fi
  if [[ -n "$target" && -n "$local_dir" ]]; then
    printf 'provide either target or results-dir, not both\n' >&2
    exit 1
  fi
  if [[ -z "$target" && -z "$local_dir" ]]; then
    printf 'provide target or results-dir\n' >&2
    exit 1
  fi
  if [[ -n "$local_dir" ]]; then
    if [[ -n "${INPUT_WORKFLOW:-}" || -n "${INPUT_PREFIX:-}" || -n "${INPUT_LIMIT:-}" || "$include_wd" == "true" ]]; then
      printf 'workflow, prefix, limit, and include-workflow-dispatch only apply when target is set\n' >&2
      exit 1
    fi
    if [[ -L "$local_dir" ]]; then
      printf 'results-dir %s is a symlink\n' "$local_dir" >&2
      exit 1
    fi
    if [[ ! -d "$local_dir" ]]; then
      printf 'results-dir %s is not an existing directory\n' "$local_dir" >&2
      exit 1
    fi
  elif [[ "$rebuild_index" == "true" ]]; then
    printf 'rebuild-index only applies when results-dir is set\n' >&2
    exit 1
  fi
}

case "$mode" in
  pull)
    validate_inputs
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
    if [[ -n "${INPUT_RESULTS_DIR:-}" ]]; then
      if [[ "${INPUT_REBUILD_INDEX:-}" == "true" ]]; then
        livingproof results index rebuild --store "$INPUT_RESULTS_DIR"
      fi
    else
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
      if [[ "${INPUT_INCLUDE_WORKFLOW_DISPATCH:-}" == "true" ]]; then
        args+=(--include-workflow-dispatch)
      fi
      args+=(--output "$results_dir")
      livingproof "${args[@]}"
    fi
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
    selected_results_dir="${INPUT_RESULTS_DIR:-$results_dir}"
    if [[ -n "${INPUT_RESULTS_DIR:-}" ]]; then
      if [[ -L "$selected_results_dir" ]]; then
        printf 'results-dir %s is a symlink\n' "$selected_results_dir" >&2
        exit 1
      fi
      if [[ ! -d "$selected_results_dir" ]]; then
        printf 'results-dir %s is not an existing directory\n' "$selected_results_dir" >&2
        exit 1
      fi
    fi
    livingproof report assemble --results-dir "$selected_results_dir" --output "$INPUT_OUTPUT"
    ;;
  container)
    validate_inputs
    resolved_image="${INPUT_IMAGE}"
    if [[ -n "${INPUT_IMAGE_VERSION:-}" ]]; then
      resolved_image="${resolved_image}:${INPUT_IMAGE_VERSION}"
    fi
    action_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    output_dir="$(dirname "$INPUT_OUTPUT")"
    mkdir -p "$output_dir"
    host_uid="$(id -u)"
    host_gid="$(id -g)"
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
      -e "INPUT_RESULTS_DIR=${INPUT_RESULTS_DIR:-}"
      -e "INPUT_REBUILD_INDEX=${INPUT_REBUILD_INDEX:-}"
      -e "INPUT_WORKFLOW=${INPUT_WORKFLOW:-}"
      -e "INPUT_PREFIX=${INPUT_PREFIX:-}"
      -e "INPUT_LIMIT=${INPUT_LIMIT:-}"
      -e "INPUT_INCLUDE_WORKFLOW_DISPATCH=${INPUT_INCLUDE_WORKFLOW_DISPATCH:-}"
      -e "INPUT_RESULTS_GITHUB_ACTIONS_VERSION=${INPUT_RESULTS_GITHUB_ACTIONS_VERSION:-}"
      -e "INPUT_REPORTER_VERSION=${INPUT_REPORTER_VERSION:-}"
      -e "INPUT_RESULTS_VERSION=${INPUT_RESULTS_VERSION:-}"
      -e "INPUT_PACKAGES=${INPUT_PACKAGES:-}"
      -e "INPUT_OUTPUT=${INPUT_OUTPUT}"
      -e "DEFAULT_RESULTS_DIR=${results_dir}"
      -e "HOST_UID=${host_uid}"
      -e "HOST_GID=${host_gid}"
    )
    if [[ "$output_dir" != "$tmp" && "$output_dir" != "${tmp}/"* ]]; then
      docker_args+=(-v "${output_dir}:${output_dir}")
    fi
    if [[ -n "${INPUT_RESULTS_DIR:-}" && "$INPUT_RESULTS_DIR" != "$tmp" && "$INPUT_RESULTS_DIR" != "${tmp}/"* ]]; then
      mount_mode=":ro"
      if [[ "${INPUT_REBUILD_INDEX:-}" == "true" ]]; then
        mount_mode=""
      fi
      docker_args+=(-v "${INPUT_RESULTS_DIR}:${INPUT_RESULTS_DIR}${mount_mode}")
    fi
    if [[ -n "${INPUT_RESULTS_DIR:-}" ]]; then
      if [[ "${INPUT_REBUILD_INDEX:-}" == "true" ]]; then
        docker_cmd='bash /action/run.sh pull && bash /action/run.sh assemble && chown -R "$HOST_UID:$HOST_GID" "$INPUT_OUTPUT" && chown "$HOST_UID:$HOST_GID" "$INPUT_RESULTS_DIR/index.json"'
      else
        docker_cmd='bash /action/run.sh pull && bash /action/run.sh assemble && chown -R "$HOST_UID:$HOST_GID" "$INPUT_OUTPUT"'
      fi
    else
      docker_cmd='bash /action/run.sh pull && bash /action/run.sh assemble && chown -R "$HOST_UID:$HOST_GID" "$INPUT_OUTPUT" "$DEFAULT_RESULTS_DIR"'
    fi
    docker "${docker_args[@]}" "$resolved_image" -c "$docker_cmd"
    ;;
  *)
    printf 'usage: run.sh pull|assemble|container\n' >&2
    exit 2
    ;;
esac
