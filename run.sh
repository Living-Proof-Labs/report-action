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
tmp="${tmp%/}"
[[ -z "$tmp" ]] && tmp="/"
results_dir="$tmp/livingproof-report-results"

strip_trailing_slashes() {
  local path="$1"
  while [[ "$path" != "/" && "$path" == */ ]]; do
    path="${path%/}"
  done
  printf '%s' "$path"
}

validate_results_dir() {
  local raw="$1"
  local cleaned
  cleaned="$(strip_trailing_slashes "$raw")"
  if [[ -z "$cleaned" ]]; then
    printf 'results-dir is empty\n' >&2
    exit 1
  fi
  local probe=""
  local rest="$cleaned"
  if [[ "$rest" == /* ]]; then
    probe="/"
    rest="${rest#/}"
  fi
  local part
  local -a parts=()
  IFS='/' read -r -a parts <<<"$rest"
  for part in "${parts[@]+"${parts[@]}"}"; do
    [[ -z "$part" || "$part" == "." ]] && continue
    if [[ "$part" == ".." ]]; then
      printf 'results-dir %s must not contain parent segments\n' "$raw" >&2
      exit 1
    fi
    if [[ "$probe" == "/" ]]; then
      probe="/$part"
    elif [[ -n "$probe" ]]; then
      probe="$probe/$part"
    else
      probe="$part"
    fi
    if [[ -L "$probe" ]]; then
      printf 'results-dir %s contains symlink component %s\n' "$raw" "$probe" >&2
      exit 1
    fi
  done
  if [[ ! -d "$cleaned" ]]; then
    printf 'results-dir %s is not an existing directory\n' "$raw" >&2
    exit 1
  fi
}

validate_inputs() {
  case "${INPUT_COMPRESS_EVIDENCE:-}" in
    ""|true|false) ;;
    *)
      printf 'compress-evidence must be true or false: %s\n' "$INPUT_COMPRESS_EVIDENCE" >&2
      exit 1
      ;;
  esac
  case "${INPUT_COMPRESS_TRIAL_DATA:-}" in
    ""|true|false) ;;
    *)
      printf 'compress-trial-data must be true or false: %s\n' "$INPUT_COMPRESS_TRIAL_DATA" >&2
      exit 1
      ;;
  esac
  case "${INPUT_PRESERVE_PREVIOUS:-}" in
    ""|true|false) ;;
    *)
      printf 'preserve-previous must be true or false: %s\n' "$INPUT_PRESERVE_PREVIOUS" >&2
      exit 1
      ;;
  esac
  if [[ "${INPUT_PRESERVE_PREVIOUS:-}" == "true" ]]; then
    if [[ -n "${INPUT_TARGET:-}" || -n "${INPUT_RESULTS_DIR:-}" || -n "${INPUT_VIEWER_DIR:-}" || -n "${INPUT_VERSIONED_WORKFLOW:-}" || -n "${INPUT_ROLLING_VIEWER:-}" || -n "${INPUT_REPORT_VERSION:-}" || -n "${INPUT_WORKFLOW:-}" || -n "${INPUT_PREFIX:-}" || -n "${INPUT_LIMIT:-}" || "${INPUT_REBUILD_INDEX:-}" == "true" || "${INPUT_INCLUDE_WORKFLOW_DISPATCH:-}" == "true" || "${INPUT_COMPRESS_EVIDENCE:-}" == "true" || "${INPUT_COMPRESS_TRIAL_DATA:-}" == "true" ]]; then
      printf 'preserve-previous cannot be combined with other source, version, workflow, or compression inputs\n' >&2
      exit 1
    fi
    if [[ -z "${INPUT_PREVIOUS_SITE:-}" ]]; then
      printf 'preserve-previous requires previous-site\n' >&2
      exit 1
    fi
    return 0
  fi
  if [[ -n "${INPUT_VERSIONED_WORKFLOW:-}" ]]; then
    if [[ -n "${INPUT_TARGET:-}" || -n "${INPUT_RESULTS_DIR:-}" || -n "${INPUT_VIEWER_DIR:-}" || -n "${INPUT_REPORT_VERSION:-}" ]]; then
      printf 'versioned-workflow cannot be combined with target, results-dir, viewer-dir or report-version\n' >&2
      exit 1
    fi
    if [[ "$INPUT_VERSIONED_WORKFLOW" != ?*:* ]]; then
      printf 'versioned-workflow must be owner/repo:workflow.yml\n' >&2
      exit 1
    fi
    return 0
  fi
  if [[ -n "${INPUT_VIEWER_DIR:-}" ]]; then
    if [[ -n "${INPUT_TARGET:-}" || -n "${INPUT_RESULTS_DIR:-}" ]]; then
      printf 'provide viewer-dir, target or results-dir, not more than one\n' >&2
      exit 1
    fi
    if [[ -z "${INPUT_REPORT_VERSION:-}" ]]; then
      printf 'viewer-dir requires report-version\n' >&2
      exit 1
    fi
    if [[ -n "${INPUT_ROLLING_VIEWER:-}" && "${INPUT_COMPRESS_EVIDENCE:-}" != "true" && "${INPUT_COMPRESS_TRIAL_DATA:-}" != "true" ]]; then
      printf 'rolling-viewer with viewer-dir requires compress-evidence or compress-trial-data\n' >&2
      exit 1
    fi
    return 0
  fi
  if [[ -n "${INPUT_ROLLING_VIEWER:-}" ]]; then
    printf 'rolling-viewer requires versioned-workflow or viewer-dir\n' >&2
    exit 1
  fi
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
    validate_results_dir "$local_dir"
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
    if [[ -n "${INPUT_VIEWER_DIR:-}" || -n "${INPUT_VERSIONED_WORKFLOW:-}" || "${INPUT_PRESERVE_PREVIOUS:-}" == "true" ]]; then
      exit 0
    elif [[ -n "${INPUT_RESULTS_DIR:-}" ]]; then
      if [[ "${INPUT_REBUILD_INDEX:-}" == "true" ]]; then
        clean_results_dir="$(strip_trailing_slashes "$INPUT_RESULTS_DIR")"
        livingproof results index rebuild --store "$clean_results_dir"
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
    if [[ "${INPUT_PRESERVE_PREVIOUS:-}" == "true" ]]; then
      versioned_args=(report versioned --preserve-previous --output "$INPUT_OUTPUT")
    elif [[ -n "${INPUT_VERSIONED_WORKFLOW:-}" ]]; then
      versioned_args=(report versioned --github-repository "${INPUT_VERSIONED_WORKFLOW%%:*}" --github-workflow "${INPUT_VERSIONED_WORKFLOW#*:}" --output "$INPUT_OUTPUT")
      if [[ -n "${INPUT_ROLLING_VIEWER:-}" ]]; then
        versioned_args+=(--rolling-viewer "$INPUT_ROLLING_VIEWER")
      fi
    else
      if [[ -n "${INPUT_VIEWER_DIR:-}" ]]; then
        versioned_viewer="$INPUT_VIEWER_DIR"
        versioned_output="$INPUT_OUTPUT"
      else
        selected_results_dir="$results_dir"
        if [[ -n "${INPUT_RESULTS_DIR:-}" ]]; then
          validate_results_dir "$INPUT_RESULTS_DIR"
          selected_results_dir="$(strip_trailing_slashes "$INPUT_RESULTS_DIR")"
        fi
        livingproof report assemble --results-dir "$selected_results_dir" --output "$INPUT_OUTPUT"
        versioned_viewer="$INPUT_OUTPUT"
        versioned_output="$(strip_trailing_slashes "$INPUT_OUTPUT")/reports"
      fi
      versioned_args=(report versioned --version "${INPUT_REPORT_VERSION:-}" --viewer-dir "$versioned_viewer" --output "$versioned_output")
    fi
    if [[ "${INPUT_PRESERVE_PREVIOUS:-}" == "true" || -n "${INPUT_REPORT_VERSION:-}" || -n "${INPUT_VERSIONED_WORKFLOW:-}" ]]; then
      if [[ -n "${INPUT_KEEP_VERSIONS:-}" ]]; then
        versioned_args+=(--keep "$INPUT_KEEP_VERSIONS")
      fi
      if [[ -n "${INPUT_PREVIOUS_SITE:-}" ]]; then
        versioned_args+=(--previous-site "$INPUT_PREVIOUS_SITE")
      fi
      if [[ -n "${INPUT_PROTECT_VERSIONS:-}" ]]; then
        while IFS= read -r protected_version; do
          protected_version="${protected_version#"${protected_version%%[![:space:]]*}"}"
          protected_version="${protected_version%"${protected_version##*[![:space:]]}"}"
          if [[ -n "$protected_version" ]]; then
            versioned_args+=(--protect "$protected_version")
          fi
        done < <(printf "%s\n" "$INPUT_PROTECT_VERSIONS" | tr ",\r" "\n\n")
      fi
      if [[ -n "${INPUT_MAX_SITE_SIZE_MB:-}" ]]; then
        versioned_args+=(--max-site-size-mb "$INPUT_MAX_SITE_SIZE_MB")
      fi
      if [[ "${INPUT_COMPRESS_EVIDENCE:-}" == "true" || "${INPUT_COMPRESS_TRIAL_DATA:-}" == "true" ]]; then
        if [[ "${INPUT_COMPRESS_TRIAL_DATA:-}" == "true" ]]; then
          versioned_args+=(--compress-trial-data)
        fi
        versioned_args+=(--compress)
        if [[ -z "${INPUT_VIEWER_DIR:-}" && -z "${INPUT_VERSIONED_WORKFLOW:-}" ]]; then
          versioned_args+=(--compress-rolling "$INPUT_OUTPUT")
        elif [[ -n "${INPUT_VIEWER_DIR:-}" && -n "${INPUT_ROLLING_VIEWER:-}" ]]; then
          versioned_args+=(--compress-rolling "$INPUT_ROLLING_VIEWER")
        fi
      fi
      livingproof "${versioned_args[@]}"
    fi
    ;;
  container)
    validate_inputs
    clean_results_dir=""
    if [[ -n "${INPUT_RESULTS_DIR:-}" ]]; then
      clean_results_dir="$(strip_trailing_slashes "$INPUT_RESULTS_DIR")"
      if [[ "$clean_results_dir" != /* ]]; then
        printf 'results-dir must be an absolute path in container mode: %s\n' "$INPUT_RESULTS_DIR" >&2
        exit 1
      fi
    fi
    resolved_image="${INPUT_IMAGE}"
    if [[ -n "${INPUT_IMAGE_VERSION:-}" ]]; then
      resolved_image="${resolved_image}:${INPUT_IMAGE_VERSION}"
    fi
    action_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    output_dir="$(strip_trailing_slashes "$(dirname "$INPUT_OUTPUT")")"
    mkdir -p "$output_dir"
    host_uid="$(id -u)"
    host_gid="$(id -g)"
    docker_args=(
      run --rm
      --user 0
      --entrypoint bash
      -v "${tmp}:${tmp}"
      -v "${action_dir}:/action:ro"
      -e "RUNNER_TEMP=${tmp}"
      -e "GH_TOKEN=${GH_TOKEN:-}"
      -e "GITHUB_REPOSITORY=${GITHUB_REPOSITORY:-}"
      -e "GITHUB_WORKFLOW_REF=${GITHUB_WORKFLOW_REF:-}"
      -e "INPUT_TARGET=${INPUT_TARGET:-}"
      -e "INPUT_RESULTS_DIR=${clean_results_dir}"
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
      -e "INPUT_REPORT_VERSION=${INPUT_REPORT_VERSION:-}"
      -e "INPUT_KEEP_VERSIONS=${INPUT_KEEP_VERSIONS:-}"
      -e "INPUT_PREVIOUS_SITE=${INPUT_PREVIOUS_SITE:-}"
      -e "INPUT_PRESERVE_PREVIOUS=${INPUT_PRESERVE_PREVIOUS:-}"
      -e "INPUT_VIEWER_DIR=${INPUT_VIEWER_DIR:-}"
      -e "INPUT_VERSIONED_WORKFLOW=${INPUT_VERSIONED_WORKFLOW:-}"
      -e "INPUT_ROLLING_VIEWER=${INPUT_ROLLING_VIEWER:-}"
      -e "INPUT_COMPRESS_EVIDENCE=${INPUT_COMPRESS_EVIDENCE:-}"
      -e "INPUT_COMPRESS_TRIAL_DATA=${INPUT_COMPRESS_TRIAL_DATA:-}"
      -e "INPUT_PROTECT_VERSIONS=${INPUT_PROTECT_VERSIONS:-}"
      -e "INPUT_MAX_SITE_SIZE_MB=${INPUT_MAX_SITE_SIZE_MB:-}"
      -e "DEFAULT_RESULTS_DIR=${results_dir}"
      -e "HOST_UID=${host_uid}"
      -e "HOST_GID=${host_gid}"
    )
    if [[ "$output_dir" != "$tmp" && "$output_dir" != "${tmp}/"* ]]; then
      docker_args+=(-v "${output_dir}:${output_dir}")
    fi
    # Docker mounts are an Action concern. Reuse an existing writable mount
    # when the viewer is the output's parent or the temporary directory.
    mount_container_viewer() {
      local viewer normalized parent temp
      viewer="$1"
      normalized="$(realpath -m -s -- "$viewer")"
      parent="$(realpath -m -s -- "$output_dir")"
      temp="$(realpath -m -s -- "$tmp")"
      if [[ "$normalized" == "$parent" || "$normalized" == "$temp" ]]; then
        return 0
      fi
      if [[ "$2" == "ro" ]]; then
        docker_args+=(-v "${viewer}:${viewer}:ro")
      else
        docker_args+=(-v "${viewer}:${viewer}")
      fi
    }
    if [[ -n "${INPUT_VIEWER_DIR:-}" ]]; then
      if [[ "$INPUT_VIEWER_DIR" != /* ]]; then
        printf 'viewer-dir must be an absolute path in container mode: %s\n' "$INPUT_VIEWER_DIR" >&2
        exit 1
      fi
      mount_container_viewer "$INPUT_VIEWER_DIR" ro
    fi
    if [[ -n "${INPUT_ROLLING_VIEWER:-}" ]]; then
      if [[ "$INPUT_ROLLING_VIEWER" != /* ]]; then
        printf 'rolling-viewer must be an absolute path in container mode: %s\n' "$INPUT_ROLLING_VIEWER" >&2
        exit 1
      fi
      mount_container_viewer "$INPUT_ROLLING_VIEWER" rw
    fi
    if [[ -n "$clean_results_dir" && "$clean_results_dir" != "$output_dir" ]]; then
      if [[ "${INPUT_REBUILD_INDEX:-}" == "true" ]]; then
        if [[ "$clean_results_dir" != "$tmp" && "$clean_results_dir" != "${tmp}/"* ]]; then
          docker_args+=(-v "${clean_results_dir}:${clean_results_dir}")
        fi
      elif [[ "$clean_results_dir" != "$tmp" ]]; then
        docker_args+=(-v "${clean_results_dir}:${clean_results_dir}:ro")
      fi
    fi
    if [[ -n "$clean_results_dir" ]]; then
      if [[ "${INPUT_REBUILD_INDEX:-}" == "true" ]]; then
        docker_cmd='status=0; bash /action/run.sh pull && bash /action/run.sh assemble || status=$?; if [ -e "$INPUT_OUTPUT" ] || [ -L "$INPUT_OUTPUT" ]; then chown -hR -- "$HOST_UID:$HOST_GID" "$INPUT_OUTPUT"; fi; if [ -f "$INPUT_RESULTS_DIR/index.json" ] && [ ! -L "$INPUT_RESULTS_DIR/index.json" ]; then chown -h -- "$HOST_UID:$HOST_GID" "$INPUT_RESULTS_DIR/index.json"; fi; exit "$status"'
      else
        docker_cmd='status=0; bash /action/run.sh pull && bash /action/run.sh assemble || status=$?; if [ -e "$INPUT_OUTPUT" ] || [ -L "$INPUT_OUTPUT" ]; then chown -hR -- "$HOST_UID:$HOST_GID" "$INPUT_OUTPUT"; fi; exit "$status"'
      fi
    else
      docker_cmd='status=0; bash /action/run.sh pull && bash /action/run.sh assemble || status=$?; if [ -e "$INPUT_OUTPUT" ] || [ -L "$INPUT_OUTPUT" ]; then chown -hR -- "$HOST_UID:$HOST_GID" "$INPUT_OUTPUT"; fi; if [ -e "$DEFAULT_RESULTS_DIR" ] || [ -L "$DEFAULT_RESULTS_DIR" ]; then chown -hR -- "$HOST_UID:$HOST_GID" "$DEFAULT_RESULTS_DIR"; fi; exit "$status"'
    fi
    ownership_cmd='if [ -n "$INPUT_ROLLING_VIEWER" ] && [ -d "$INPUT_ROLLING_VIEWER" ] && [ ! -L "$INPUT_ROLLING_VIEWER" ]; then chown -hR -- "$HOST_UID:$HOST_GID" "$INPUT_ROLLING_VIEWER"; fi; if [ -n "$INPUT_VIEWER_DIR" ] || [ -n "$INPUT_VERSIONED_WORKFLOW" ] || [ "${INPUT_PRESERVE_PREVIOUS:-}" = true ]; then site_output="$INPUT_OUTPUT"; while [ "$site_output" != / ] && [ "${site_output%/}" != "$site_output" ]; do site_output="${site_output%/}"; done; site_error="$(dirname -- "$site_output")/404.html"; if [ "$(basename -- "$site_output")" = reports ] && [ -f "$site_error" ] && [ ! -L "$site_error" ] && grep -q "livingproof-versioned-reports-404:begin" "$site_error"; then chown -h -- "$HOST_UID:$HOST_GID" "$site_error"; fi; fi; '
    docker_cmd="${docker_cmd%exit \"\$status\"}${ownership_cmd}exit \"\$status\""
    docker "${docker_args[@]}" "$resolved_image" -c "$docker_cmd"
    ;;
  *)
    printf 'usage: run.sh pull|assemble|container\n' >&2
    exit 2
    ;;
esac
