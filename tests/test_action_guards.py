# SPDX-License-Identifier: Apache-2.0
"""Guards for the thin report action. Each test fails when its guard is removed."""

import hashlib
import json
import os
import re
import subprocess
import tomllib
from pathlib import Path

import livingproof_results
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
RUN_SH = ROOT / "run.sh"
ACTION = ROOT / "action.yml"
README = ROOT / "README.md"
VERIFY_WORKFLOW = ROOT / ".github" / "workflows" / "verify.yml"
RELEASE_WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
MANUAL_WORKFLOW = ROOT / ".github" / "workflows" / "manual.yml"
PYPROJECT = ROOT / "pyproject.toml"

# Same surfaces verify-action refuses. contents: write on the release job is
# the semantic-release workflow and is not in this list.
_PAGES_WRITE = re.compile(r"pages:\s*write")
_STEP_SUMMARY = re.compile(r"GITHUB_STEP_SUMMARY")
# Permission keys whose write grant is reporting. contents: write on the release
# job is intentionally absent. statuses is included with the keys REPORTING names.
_REPORTING_WRITE_KEYS = frozenset({"pull-requests", "issues", "checks", "pages", "statuses"})
# The manual deploy's permissions, and the one stale-deploy summary line.
_DEPLOY_DOCS_PERMISSIONS = {
    "contents": "read",
    "pages": "write",
    "id-token": "write",
}
_STALE_DEPLOY_SUMMARY = 'with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:'
REPORTING = (
    re.compile(r"pull-requests:\s*write"),
    re.compile(r"checks:\s*write"),
    _PAGES_WRITE,
    re.compile(r"issues:\s*write"),
    _STEP_SUMMARY,
    re.compile(r"createComment"),
    re.compile(r"createReviewComment"),
    re.compile(r"actions/github-script"),
    re.compile(r"peter-evans/create-or-update-comment"),
    re.compile(r"marocchino/sticky-pull-request-comment"),
    re.compile(r"peaceiris/actions-gh-pages"),
    re.compile(r"upload-pages-artifact"),
    re.compile(r"dorny/test-reporter"),
    re.compile(r"github\.rest\.issues"),
    re.compile(r"github\.rest\.pulls"),
    re.compile(r"github\.rest\.checks"),
)

# Stripped run.sh lines. Assemble's --output is the caller's publish folder.
# Extra helpers validate target/results-dir/boolean inputs and symlink components.
RUN_SH_LINES = [
    "set -euo pipefail",
    'mode="${1:?usage: run.sh pull|assemble|container}"',
    'tmp="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"',
    'tmp="${tmp%/}"',
    '[[ -z "$tmp" ]] && tmp="/"',
    'results_dir="$tmp/livingproof-report-results"',
    "strip_trailing_slashes() {",
    'local path="$1"',
    'while [[ "$path" != "/" && "$path" == */ ]]; do',
    'path="${path%/}"',
    "done",
    "printf '%s' \"$path\"",
    "}",
    "validate_results_dir() {",
    'local raw="$1"',
    "local cleaned",
    'cleaned="$(strip_trailing_slashes "$raw")"',
    'if [[ -z "$cleaned" ]]; then',
    "printf 'results-dir is empty\\n' >&2",
    "exit 1",
    "fi",
    'local probe=""',
    'local rest="$cleaned"',
    'if [[ "$rest" == /* ]]; then',
    'probe="/"',
    'rest="${rest#/}"',
    "fi",
    "local part",
    "local -a parts=()",
    "IFS='/' read -r -a parts <<<\"$rest\"",
    'for part in "${parts[@]+"${parts[@]}"}"; do',
    '[[ -z "$part" || "$part" == "." ]] && continue',
    'if [[ "$part" == ".." ]]; then',
    "printf 'results-dir %s must not contain parent segments\\n' \"$raw\" >&2",
    "exit 1",
    "fi",
    'if [[ "$probe" == "/" ]]; then',
    'probe="/$part"',
    'elif [[ -n "$probe" ]]; then',
    'probe="$probe/$part"',
    "else",
    'probe="$part"',
    "fi",
    'if [[ -L "$probe" ]]; then',
    'printf \'results-dir %s contains symlink component %s\\n\' "$raw" "$probe" >&2',
    "exit 1",
    "fi",
    "done",
    'if [[ ! -d "$cleaned" ]]; then',
    "printf 'results-dir %s is not an existing directory\\n' \"$raw\" >&2",
    "exit 1",
    "fi",
    "}",
    "validate_inputs() {",
    'case "${INPUT_COMPRESS_EVIDENCE:-}" in',
    '""|true|false) ;;',
    "*)",
    "printf 'compress-evidence must be true or false: %s\\n' \"$INPUT_COMPRESS_EVIDENCE\" >&2",
    "exit 1",
    ";;",
    "esac",
    'case "${INPUT_COMPRESS_TRIAL_DATA:-}" in',
    '""|true|false) ;;',
    "*)",
    "printf 'compress-trial-data must be true or false: %s\\n' \"$INPUT_COMPRESS_TRIAL_DATA\" >&2",
    "exit 1",
    ";;",
    "esac",
    'case "${INPUT_PRESERVE_PREVIOUS:-}" in',
    '""|true|false) ;;',
    "*)",
    "printf 'preserve-previous must be true or false: %s\\n' \"$INPUT_PRESERVE_PREVIOUS\" >&2",
    "exit 1",
    ";;",
    "esac",
    'if [[ "${INPUT_PRESERVE_PREVIOUS:-}" == "true" ]]; then',
    'if [[ -n "${INPUT_TARGET:-}" || -n "${INPUT_RESULTS_DIR:-}" || -n "${INPUT_VIEWER_DIR:-}" || -n "${INPUT_VERSIONED_WORKFLOW:-}" || -n "${INPUT_ROLLING_VIEWER:-}" || -n "${INPUT_REPORT_VERSION:-}" || -n "${INPUT_WORKFLOW:-}" || -n "${INPUT_PREFIX:-}" || -n "${INPUT_LIMIT:-}" || "${INPUT_REBUILD_INDEX:-}" == "true" || "${INPUT_INCLUDE_WORKFLOW_DISPATCH:-}" == "true" || "${INPUT_COMPRESS_EVIDENCE:-}" == "true" || "${INPUT_COMPRESS_TRIAL_DATA:-}" == "true" ]]; then',
    "printf 'preserve-previous cannot be combined with other source, version, workflow, or compression inputs\\n' >&2",
    "exit 1",
    "fi",
    'if [[ -z "${INPUT_PREVIOUS_SITE:-}" ]]; then',
    "printf 'preserve-previous requires previous-site\\n' >&2",
    "exit 1",
    "fi",
    "return 0",
    "fi",
    'if [[ -n "${INPUT_VERSIONED_WORKFLOW:-}" ]]; then',
    'if [[ -n "${INPUT_TARGET:-}" || -n "${INPUT_RESULTS_DIR:-}" || -n "${INPUT_VIEWER_DIR:-}" || -n "${INPUT_REPORT_VERSION:-}" ]]; then',
    "printf 'versioned-workflow cannot be combined with target, results-dir, viewer-dir or report-version\\n' >&2",
    "exit 1",
    "fi",
    'if [[ "$INPUT_VERSIONED_WORKFLOW" != ?*:* ]]; then',
    "printf 'versioned-workflow must be owner/repo:workflow.yml\\n' >&2",
    "exit 1",
    "fi",
    "return 0",
    "fi",
    'if [[ -n "${INPUT_VIEWER_DIR:-}" ]]; then',
    'if [[ -n "${INPUT_TARGET:-}" || -n "${INPUT_RESULTS_DIR:-}" ]]; then',
    "printf 'provide viewer-dir, target or results-dir, not more than one\\n' >&2",
    "exit 1",
    "fi",
    'if [[ -z "${INPUT_REPORT_VERSION:-}" ]]; then',
    "printf 'viewer-dir requires report-version\\n' >&2",
    "exit 1",
    "fi",
    'if [[ -n "${INPUT_ROLLING_VIEWER:-}" && "${INPUT_COMPRESS_EVIDENCE:-}" != "true" && "${INPUT_COMPRESS_TRIAL_DATA:-}" != "true" ]]; then',
    "printf 'rolling-viewer with viewer-dir requires compress-evidence or compress-trial-data\\n' >&2",
    "exit 1",
    "fi",
    "return 0",
    "fi",
    'if [[ -n "${INPUT_ROLLING_VIEWER:-}" ]]; then',
    "printf 'rolling-viewer requires versioned-workflow or viewer-dir\\n' >&2",
    "exit 1",
    "fi",
    'local target="${INPUT_TARGET:-}"',
    'local local_dir="${INPUT_RESULTS_DIR:-}"',
    'local rebuild_index="${INPUT_REBUILD_INDEX:-}"',
    'local include_wd="${INPUT_INCLUDE_WORKFLOW_DISPATCH:-}"',
    'if [[ "$rebuild_index" != "" && "$rebuild_index" != "true" && "$rebuild_index" != "false" ]]; then',
    "printf 'rebuild-index must be true or false: %s\\n' \"$rebuild_index\" >&2",
    "exit 1",
    "fi",
    'if [[ "$include_wd" != "" && "$include_wd" != "true" && "$include_wd" != "false" ]]; then',
    "printf 'include-workflow-dispatch must be true or false: %s\\n' \"$include_wd\" >&2",
    "exit 1",
    "fi",
    'if [[ -n "$target" && -n "$local_dir" ]]; then',
    "printf 'provide either target or results-dir, not both\\n' >&2",
    "exit 1",
    "fi",
    'if [[ -z "$target" && -z "$local_dir" ]]; then',
    "printf 'provide target or results-dir\\n' >&2",
    "exit 1",
    "fi",
    'if [[ -n "$local_dir" ]]; then',
    'if [[ -n "${INPUT_WORKFLOW:-}" || -n "${INPUT_PREFIX:-}" || -n "${INPUT_LIMIT:-}" || "$include_wd" == "true" ]]; then',
    "printf 'workflow, prefix, limit, and include-workflow-dispatch only apply when target is set\\n' >&2",
    "exit 1",
    "fi",
    'validate_results_dir "$local_dir"',
    'elif [[ "$rebuild_index" == "true" ]]; then',
    "printf 'rebuild-index only applies when results-dir is set\\n' >&2",
    "exit 1",
    "fi",
    "}",
    'case "$mode" in',
    "pull)",
    "validate_inputs",
    "install_specs=()",
    'if [[ -n "${INPUT_RESULTS_GITHUB_ACTIONS_VERSION:-}" ]]; then',
    'install_specs+=("livingproof-results-github-actions=$INPUT_RESULTS_GITHUB_ACTIONS_VERSION")',
    "fi",
    'if [[ -n "${INPUT_REPORTER_VERSION:-}" ]]; then',
    'install_specs+=("livingproof-reporter=$INPUT_REPORTER_VERSION")',
    "fi",
    'if [[ -n "${INPUT_RESULTS_VERSION:-}" ]]; then',
    'install_specs+=("livingproof-results=$INPUT_RESULTS_VERSION")',
    "fi",
    'if [[ -n "${INPUT_PACKAGES:-}" ]]; then',
    "IFS=$' \\t\\r\\n' read -r -d '' -a extra_packages <<<\"$INPUT_PACKAGES\" || true",
    'for pkg_spec in "${extra_packages[@]+"${extra_packages[@]}"}"; do',
    'if [[ -n "$pkg_spec" ]]; then',
    'if [[ "$pkg_spec" == -* || "$pkg_spec" != ?*=?* ]]; then',
    "printf 'package spec must be NAME=VERSION: %s\\n' \"$pkg_spec\" >&2",
    "exit 1",
    "fi",
    'install_specs+=("$pkg_spec")',
    "fi",
    "done",
    "fi",
    "if [[ ${#install_specs[@]} -gt 0 ]]; then",
    'livingproof install "${install_specs[@]}"',
    "fi",
    'if [[ -n "${INPUT_VIEWER_DIR:-}" || -n "${INPUT_VERSIONED_WORKFLOW:-}" || "${INPUT_PRESERVE_PREVIOUS:-}" == "true" ]]; then',
    "exit 0",
    'elif [[ -n "${INPUT_RESULTS_DIR:-}" ]]; then',
    'if [[ "${INPUT_REBUILD_INDEX:-}" == "true" ]]; then',
    'clean_results_dir="$(strip_trailing_slashes "$INPUT_RESULTS_DIR")"',
    'livingproof results index rebuild --store "$clean_results_dir"',
    "fi",
    "else",
    'workflow="${INPUT_WORKFLOW:-}"',
    'prefix="${INPUT_PREFIX:-}"',
    'if [[ -n "${GITHUB_REPOSITORY:-}" && "${INPUT_TARGET:-}" == "${GITHUB_REPOSITORY}" ]]; then',
    'if [[ -z "$workflow" && "${GITHUB_WORKFLOW_REF:-}" == */.github/workflows/* ]]; then',
    'workflow_ref_path="${GITHUB_WORKFLOW_REF%%@*}"',
    'workflow="${workflow_ref_path##*/}"',
    "fi",
    'if [[ -z "$prefix" && -n "$workflow" ]]; then',
    'prefix="livingproof-results-"',
    "fi",
    "fi",
    'args=(results-github-actions load "$INPUT_TARGET")',
    'if [[ -n "$workflow" ]]; then',
    'args+=(--workflow "$workflow")',
    "fi",
    'if [[ -n "$prefix" ]]; then',
    'args+=(--prefix "$prefix")',
    "fi",
    'if [[ -n "${INPUT_LIMIT:-}" ]]; then',
    'args+=(--limit "$INPUT_LIMIT")',
    "fi",
    'if [[ "${INPUT_INCLUDE_WORKFLOW_DISPATCH:-}" == "true" ]]; then',
    "args+=(--include-workflow-dispatch)",
    "fi",
    'args+=(--output "$results_dir")',
    'livingproof "${args[@]}"',
    "fi",
    ";;",
    "assemble)",
    'if [[ -z "${INPUT_OUTPUT}" ]]; then',
    "printf 'output is empty\\n' >&2",
    "exit 1",
    "fi",
    'if [[ -L "$INPUT_OUTPUT" ]]; then',
    "printf 'output %s is a symlink\\n' \"$INPUT_OUTPUT\" >&2",
    "exit 1",
    "fi",
    'if [[ -e "$INPUT_OUTPUT" && ! -d "$INPUT_OUTPUT" ]]; then',
    "printf 'output %s is a file\\n' \"$INPUT_OUTPUT\" >&2",
    "exit 1",
    "fi",
    'if [[ "${INPUT_PRESERVE_PREVIOUS:-}" == "true" ]]; then',
    'versioned_args=(report versioned --preserve-previous --output "$INPUT_OUTPUT")',
    'elif [[ -n "${INPUT_VERSIONED_WORKFLOW:-}" ]]; then',
    'versioned_args=(report versioned --github-repository "${INPUT_VERSIONED_WORKFLOW%%:*}" --github-workflow "${INPUT_VERSIONED_WORKFLOW#*:}" --output "$INPUT_OUTPUT")',
    'if [[ -n "${INPUT_ROLLING_VIEWER:-}" ]]; then',
    'versioned_args+=(--rolling-viewer "$INPUT_ROLLING_VIEWER")',
    "fi",
    "else",
    'if [[ -n "${INPUT_VIEWER_DIR:-}" ]]; then',
    'versioned_viewer="$INPUT_VIEWER_DIR"',
    'versioned_output="$INPUT_OUTPUT"',
    "else",
    'selected_results_dir="$results_dir"',
    'if [[ -n "${INPUT_RESULTS_DIR:-}" ]]; then',
    'validate_results_dir "$INPUT_RESULTS_DIR"',
    'selected_results_dir="$(strip_trailing_slashes "$INPUT_RESULTS_DIR")"',
    "fi",
    'livingproof report assemble --results-dir "$selected_results_dir" --output "$INPUT_OUTPUT"',
    'versioned_viewer="$INPUT_OUTPUT"',
    'versioned_output="$(strip_trailing_slashes "$INPUT_OUTPUT")/reports"',
    "fi",
    'versioned_args=(report versioned --version "${INPUT_REPORT_VERSION:-}" --viewer-dir "$versioned_viewer" --output "$versioned_output")',
    "fi",
    'if [[ "${INPUT_PRESERVE_PREVIOUS:-}" == "true" || -n "${INPUT_REPORT_VERSION:-}" || -n "${INPUT_VERSIONED_WORKFLOW:-}" ]]; then',
    'if [[ -n "${INPUT_KEEP_VERSIONS:-}" ]]; then',
    'versioned_args+=(--keep "$INPUT_KEEP_VERSIONS")',
    "fi",
    'if [[ -n "${INPUT_PREVIOUS_SITE:-}" ]]; then',
    'versioned_args+=(--previous-site "$INPUT_PREVIOUS_SITE")',
    "fi",
    'if [[ -n "${INPUT_PROTECT_VERSIONS:-}" ]]; then',
    "while IFS= read -r protected_version; do",
    'protected_version="${protected_version#"${protected_version%%[![:space:]]*}"}"',
    'protected_version="${protected_version%"${protected_version##*[![:space:]]}"}"',
    'if [[ -n "$protected_version" ]]; then',
    'versioned_args+=(--protect "$protected_version")',
    "fi",
    'done < <(printf "%s\\n" "$INPUT_PROTECT_VERSIONS" | tr ",\\r" "\\n\\n")',
    "fi",
    'if [[ -n "${INPUT_MAX_SITE_SIZE_MB:-}" ]]; then',
    'versioned_args+=(--max-site-size-mb "$INPUT_MAX_SITE_SIZE_MB")',
    "fi",
    'if [[ "${INPUT_COMPRESS_EVIDENCE:-}" == "true" || "${INPUT_COMPRESS_TRIAL_DATA:-}" == "true" ]]; then',
    'if [[ "${INPUT_COMPRESS_TRIAL_DATA:-}" == "true" ]]; then',
    "versioned_args+=(--compress-trial-data)",
    "fi",
    "versioned_args+=(--compress)",
    'if [[ -z "${INPUT_VIEWER_DIR:-}" && -z "${INPUT_VERSIONED_WORKFLOW:-}" ]]; then',
    'versioned_args+=(--compress-rolling "$INPUT_OUTPUT")',
    'elif [[ -n "${INPUT_VIEWER_DIR:-}" && -n "${INPUT_ROLLING_VIEWER:-}" ]]; then',
    'versioned_args+=(--compress-rolling "$INPUT_ROLLING_VIEWER")',
    "fi",
    "fi",
    'livingproof "${versioned_args[@]}"',
    "fi",
    ";;",
    "container)",
    "validate_inputs",
    'clean_results_dir=""',
    'if [[ -n "${INPUT_RESULTS_DIR:-}" ]]; then',
    'clean_results_dir="$(strip_trailing_slashes "$INPUT_RESULTS_DIR")"',
    'if [[ "$clean_results_dir" != /* ]]; then',
    "printf 'results-dir must be an absolute path in container mode: %s\\n' \"$INPUT_RESULTS_DIR\" >&2",
    "exit 1",
    "fi",
    "fi",
    'resolved_image="${INPUT_IMAGE}"',
    'if [[ -n "${INPUT_IMAGE_VERSION:-}" ]]; then',
    'resolved_image="${resolved_image}:${INPUT_IMAGE_VERSION}"',
    "fi",
    'action_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"',
    'output_dir="$(strip_trailing_slashes "$(dirname "$INPUT_OUTPUT")")"',
    'mkdir -p "$output_dir"',
    'host_uid="$(id -u)"',
    'host_gid="$(id -g)"',
    "docker_args=(",
    "run --rm",
    "--user 0",
    "--entrypoint bash",
    '-v "${tmp}:${tmp}"',
    '-v "${action_dir}:/action:ro"',
    '-e "RUNNER_TEMP=${tmp}"',
    '-e "GH_TOKEN=${GH_TOKEN:-}"',
    '-e "GITHUB_REPOSITORY=${GITHUB_REPOSITORY:-}"',
    '-e "GITHUB_WORKFLOW_REF=${GITHUB_WORKFLOW_REF:-}"',
    '-e "INPUT_TARGET=${INPUT_TARGET:-}"',
    '-e "INPUT_RESULTS_DIR=${clean_results_dir}"',
    '-e "INPUT_REBUILD_INDEX=${INPUT_REBUILD_INDEX:-}"',
    '-e "INPUT_WORKFLOW=${INPUT_WORKFLOW:-}"',
    '-e "INPUT_PREFIX=${INPUT_PREFIX:-}"',
    '-e "INPUT_LIMIT=${INPUT_LIMIT:-}"',
    '-e "INPUT_INCLUDE_WORKFLOW_DISPATCH=${INPUT_INCLUDE_WORKFLOW_DISPATCH:-}"',
    '-e "INPUT_RESULTS_GITHUB_ACTIONS_VERSION=${INPUT_RESULTS_GITHUB_ACTIONS_VERSION:-}"',
    '-e "INPUT_REPORTER_VERSION=${INPUT_REPORTER_VERSION:-}"',
    '-e "INPUT_RESULTS_VERSION=${INPUT_RESULTS_VERSION:-}"',
    '-e "INPUT_PACKAGES=${INPUT_PACKAGES:-}"',
    '-e "INPUT_OUTPUT=${INPUT_OUTPUT}"',
    '-e "INPUT_REPORT_VERSION=${INPUT_REPORT_VERSION:-}"',
    '-e "INPUT_KEEP_VERSIONS=${INPUT_KEEP_VERSIONS:-}"',
    '-e "INPUT_PREVIOUS_SITE=${INPUT_PREVIOUS_SITE:-}"',
    '-e "INPUT_PRESERVE_PREVIOUS=${INPUT_PRESERVE_PREVIOUS:-}"',
    '-e "INPUT_VIEWER_DIR=${INPUT_VIEWER_DIR:-}"',
    '-e "INPUT_VERSIONED_WORKFLOW=${INPUT_VERSIONED_WORKFLOW:-}"',
    '-e "INPUT_ROLLING_VIEWER=${INPUT_ROLLING_VIEWER:-}"',
    '-e "INPUT_COMPRESS_EVIDENCE=${INPUT_COMPRESS_EVIDENCE:-}"',
    '-e "INPUT_COMPRESS_TRIAL_DATA=${INPUT_COMPRESS_TRIAL_DATA:-}"',
    '-e "INPUT_PROTECT_VERSIONS=${INPUT_PROTECT_VERSIONS:-}"',
    '-e "INPUT_MAX_SITE_SIZE_MB=${INPUT_MAX_SITE_SIZE_MB:-}"',
    '-e "DEFAULT_RESULTS_DIR=${results_dir}"',
    '-e "HOST_UID=${host_uid}"',
    '-e "HOST_GID=${host_gid}"',
    ")",
    'if [[ "$output_dir" != "$tmp" && "$output_dir" != "${tmp}/"* ]]; then',
    'docker_args+=(-v "${output_dir}:${output_dir}")',
    "fi",
    "mount_container_viewer() {",
    "local viewer normalized parent temp",
    'viewer="$1"',
    'normalized="$(realpath -m -s -- "$viewer")"',
    'parent="$(realpath -m -s -- "$output_dir")"',
    'temp="$(realpath -m -s -- "$tmp")"',
    'if [[ "$normalized" == "$parent" || "$normalized" == "$temp" ]]; then',
    "return 0",
    "fi",
    'if [[ "$2" == "ro" ]]; then',
    'docker_args+=(-v "${viewer}:${viewer}:ro")',
    "else",
    'docker_args+=(-v "${viewer}:${viewer}")',
    "fi",
    "}",
    'if [[ -n "${INPUT_VIEWER_DIR:-}" ]]; then',
    'if [[ "$INPUT_VIEWER_DIR" != /* ]]; then',
    "printf 'viewer-dir must be an absolute path in container mode: %s\\n' \"$INPUT_VIEWER_DIR\" >&2",
    "exit 1",
    "fi",
    'mount_container_viewer "$INPUT_VIEWER_DIR" ro',
    "fi",
    'if [[ -n "${INPUT_ROLLING_VIEWER:-}" ]]; then',
    'if [[ "$INPUT_ROLLING_VIEWER" != /* ]]; then',
    "printf 'rolling-viewer must be an absolute path in container mode: %s\\n' \"$INPUT_ROLLING_VIEWER\" >&2",
    "exit 1",
    "fi",
    'mount_container_viewer "$INPUT_ROLLING_VIEWER" rw',
    "fi",
    'if [[ -n "$clean_results_dir" && "$clean_results_dir" != "$output_dir" ]]; then',
    'if [[ "${INPUT_REBUILD_INDEX:-}" == "true" ]]; then',
    'if [[ "$clean_results_dir" != "$tmp" && "$clean_results_dir" != "${tmp}/"* ]]; then',
    'docker_args+=(-v "${clean_results_dir}:${clean_results_dir}")',
    "fi",
    'elif [[ "$clean_results_dir" != "$tmp" ]]; then',
    'docker_args+=(-v "${clean_results_dir}:${clean_results_dir}:ro")',
    "fi",
    "fi",
    'if [[ -n "$clean_results_dir" ]]; then',
    'if [[ "${INPUT_REBUILD_INDEX:-}" == "true" ]]; then',
    'docker_cmd=\'status=0; bash /action/run.sh pull && bash /action/run.sh assemble || status=$?; if [ -e "$INPUT_OUTPUT" ] || [ -L "$INPUT_OUTPUT" ]; then chown -hR -- "$HOST_UID:$HOST_GID" "$INPUT_OUTPUT"; fi; if [ -f "$INPUT_RESULTS_DIR/index.json" ] && [ ! -L "$INPUT_RESULTS_DIR/index.json" ]; then chown -h -- "$HOST_UID:$HOST_GID" "$INPUT_RESULTS_DIR/index.json"; fi; exit "$status"\'',
    "else",
    'docker_cmd=\'status=0; bash /action/run.sh pull && bash /action/run.sh assemble || status=$?; if [ -e "$INPUT_OUTPUT" ] || [ -L "$INPUT_OUTPUT" ]; then chown -hR -- "$HOST_UID:$HOST_GID" "$INPUT_OUTPUT"; fi; exit "$status"\'',
    "fi",
    "else",
    'docker_cmd=\'status=0; bash /action/run.sh pull && bash /action/run.sh assemble || status=$?; if [ -e "$INPUT_OUTPUT" ] || [ -L "$INPUT_OUTPUT" ]; then chown -hR -- "$HOST_UID:$HOST_GID" "$INPUT_OUTPUT"; fi; if [ -e "$DEFAULT_RESULTS_DIR" ] || [ -L "$DEFAULT_RESULTS_DIR" ]; then chown -hR -- "$HOST_UID:$HOST_GID" "$DEFAULT_RESULTS_DIR"; fi; exit "$status"\'',
    "fi",
    'ownership_cmd=\'if [ -n "$INPUT_ROLLING_VIEWER" ] && [ -d "$INPUT_ROLLING_VIEWER" ] && [ ! -L "$INPUT_ROLLING_VIEWER" ]; then chown -hR -- "$HOST_UID:$HOST_GID" "$INPUT_ROLLING_VIEWER"; fi; if [ -n "$INPUT_VIEWER_DIR" ] || [ -n "$INPUT_VERSIONED_WORKFLOW" ] || [ "${INPUT_PRESERVE_PREVIOUS:-}" = true ]; then site_output="$INPUT_OUTPUT"; while [ "$site_output" != / ] && [ "${site_output%/}" != "$site_output" ]; do site_output="${site_output%/}"; done; site_error="$(dirname -- "$site_output")/404.html"; if [ "$(basename -- "$site_output")" = reports ] && [ -f "$site_error" ] && [ ! -L "$site_error" ] && grep -q "livingproof-versioned-reports-404:begin" "$site_error"; then chown -h -- "$HOST_UID:$HOST_GID" "$site_error"; fi; fi; \'',
    'docker_cmd="${docker_cmd%exit \\"\\$status\\"}${ownership_cmd}exit \\"\\$status\\""',
    'docker "${docker_args[@]}" "$resolved_image" -c "$docker_cmd"',
    ";;",
    "*)",
    "printf 'usage: run.sh pull|assemble|container\\n' >&2",
    "exit 2",
    ";;",
    "esac",
]

ALLOWED_RUNS = {
    'bash "${{ github.action_path }}/run.sh" container',
    'bash "${{ github.action_path }}/run.sh" pull',
    'bash "${{ github.action_path }}/run.sh" assemble',
}
_FLOORED = (
    "livingproof",
    "livingproof-results",
    "livingproof-results-github-actions",
    "livingproof-reporter",
)
_ROBOT_NAME = re.compile(r"^[a-z][a-z0-9-]*$")
_REQUIREMENT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*")


def _workflows() -> list[Path]:
    return sorted((ROOT / ".github" / "workflows").glob("*.yml"))


def _code_lines(path: Path) -> list[str]:
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            lines.append(stripped)
    return lines


def _action_steps(text: str) -> list[tuple[str, str]]:
    """Return (header, body) for each item under runs.steps."""
    lines = text.splitlines()
    start = lines.index("  steps:")
    steps: list[tuple[str, str]] = []
    header = ""
    body: list[str] = []
    seen = False
    for line in lines[start + 1 :]:
        if line.startswith("    - "):
            if seen:
                steps.append((header, "\n".join(body)))
            header = line.removeprefix("    - ").strip()
            body = []
            seen = True
            continue
        if not seen:
            continue
        if line.startswith("      ") or line.strip() == "":
            body.append(line)
            continue
        break
    if seen:
        steps.append((header, "\n".join(body)))
    return steps


def _step_name(header: str, body: str) -> str:
    if header.startswith("name:"):
        return header.split(":", 1)[1].strip()
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("name:"):
            return stripped.split(":", 1)[1].strip()
    raise AssertionError(f"step has no name: {header}")


def _step_run(body: str) -> str | None:
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("run:"):
            return stripped.split(":", 1)[1].strip()
    return None


def _job(workflow_text: str, name: str) -> str:
    """Return one job body, from its key through the line before the next job."""
    lines = workflow_text.splitlines(keepends=True)
    header = f"  {name}:"
    start = next((i for i, line in enumerate(lines) if line.startswith(header)), None)
    if start is None:
        raise AssertionError(f"job {name} is missing")
    end = start + 1
    while end < len(lines) and not re.match(r"^  [A-Za-z0-9_-]+:\s*(?:#.*)?$", lines[end]):
        end += 1
    return "".join(lines[start:end])


def _fake_livingproof(tmp_path: Path) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    capture = tmp_path / "args"
    (bin_dir / "livingproof").write_text(
        "#!/bin/sh\n"
        'printf \'%s\\n\' "$@" >> "$CAPTURE_ARGS"\n'
        "printf -- '---\\n' >> \"$CAPTURE_ARGS\"\n",
        encoding="utf-8",
    )
    (bin_dir / "livingproof").chmod(0o755)
    return bin_dir, capture


def _invocations(capture: Path) -> list[list[str]]:
    blocks = capture.read_text(encoding="utf-8").split("---\n")
    return [block.splitlines() for block in blocks if block.strip()]


def _base_env(tmp_path: Path, bin_dir: Path | None = None) -> dict[str, str]:
    env = os.environ.copy()
    for name in (
        "INPUT_TARGET",
        "INPUT_RESULTS_DIR",
        "INPUT_REBUILD_INDEX",
        "INPUT_WORKFLOW",
        "INPUT_PREFIX",
        "INPUT_LIMIT",
        "INPUT_INCLUDE_WORKFLOW_DISPATCH",
        "INPUT_OUTPUT",
        "INPUT_IMAGE",
        "INPUT_IMAGE_VERSION",
        "INPUT_RESULTS_GITHUB_ACTIONS_VERSION",
        "INPUT_REPORTER_VERSION",
        "INPUT_RESULTS_VERSION",
        "INPUT_PACKAGES",
        "GH_TOKEN",
        "GITHUB_REPOSITORY",
        "GITHUB_WORKFLOW_REF",
    ):
        env.pop(name, None)
    env["RUNNER_TEMP"] = str(tmp_path)
    if bin_dir is not None:
        env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
        env["CAPTURE_ARGS"] = str(tmp_path / "args")
    return env


def _run(mode: str, env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(RUN_SH), mode],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd,
    )


def _tree_fingerprint(path: Path) -> str:
    """Hash the listing and file bytes under path. Directory bytes are the names."""
    rows: list[str] = []
    for entry in sorted(path.rglob("*"), key=lambda item: item.relative_to(path).as_posix()):
        rel = entry.relative_to(path).as_posix()
        if entry.is_symlink():
            rows.append(f"link {rel} {os.readlink(entry)}")
        elif entry.is_dir():
            rows.append(f"dir {rel}")
        else:
            digest = hashlib.sha256(entry.read_bytes()).hexdigest()
            rows.append(f"file {rel} {digest}")
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def test_action_steps_are_pull_assemble_upload():
    steps = _action_steps(ACTION.read_text(encoding="utf-8"))
    assert [_step_name(header, body) for header, body in steps] == [
        "Pull saved runs and assemble report in container",
        "Pull saved runs",
        "Assemble the report",
        "Upload the report",
    ]
    _container_header, container_body = steps[0]
    pull_header, pull_body = steps[1]
    assemble_header, assemble_body = steps[2]
    _upload_header, upload_body = steps[3]
    assert pull_header.startswith("name:")
    assert assemble_header.startswith("name:")
    assert _step_run(pull_body) == 'bash "${{ github.action_path }}/run.sh" pull'
    assert _step_run(assemble_body) == 'bash "${{ github.action_path }}/run.sh" assemble'
    assert _step_run(upload_body) is None
    assert "INPUT_RESULTS_DIR: ${{ inputs.results-dir }}" in container_body
    assert "INPUT_REBUILD_INDEX: ${{ inputs.rebuild-index }}" in container_body
    assert (
        "INPUT_INCLUDE_WORKFLOW_DISPATCH: ${{ inputs.include-workflow-dispatch }}" in container_body
    )
    assert "INPUT_PACKAGES: ${{ inputs.packages }}" in container_body
    assert "GH_TOKEN: ${{ github.token }}" in pull_body
    assert "INPUT_TARGET: ${{ inputs.target }}" in pull_body
    assert "INPUT_RESULTS_DIR: ${{ inputs.results-dir }}" in pull_body
    assert "INPUT_REBUILD_INDEX: ${{ inputs.rebuild-index }}" in pull_body
    assert "INPUT_WORKFLOW: ${{ inputs.workflow }}" in pull_body
    assert "INPUT_PREFIX: ${{ inputs.prefix }}" in pull_body
    assert "INPUT_INCLUDE_WORKFLOW_DISPATCH: ${{ inputs.include-workflow-dispatch }}" in pull_body
    assert "INPUT_PACKAGES: ${{ inputs.packages }}" in pull_body
    assert "INPUT_RESULTS_DIR: ${{ inputs.results-dir }}" in assemble_body
    assert "INPUT_OUTPUT: ${{ inputs.output }}" in assemble_body
    assert (
        "uses: actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02 # v4.6.2"
        in upload_body
    )
    assert "path: ${{ inputs.output }}" in upload_body
    assert "include-hidden-files: true" in upload_body


def test_action_run_scripts_stay_within_allowed_commands():
    text = ACTION.read_text(encoding="utf-8")
    runs = []
    for _header, body in _action_steps(text):
        run = _step_run(body)
        if run is not None:
            runs.append(run)
            assert "${{ inputs." not in run
            assert "${{ github.token }}" not in run
    assert runs == [
        'bash "${{ github.action_path }}/run.sh" container',
        'bash "${{ github.action_path }}/run.sh" pull',
        'bash "${{ github.action_path }}/run.sh" assemble',
    ]
    assert set(runs) == ALLOWED_RUNS
    assert _code_lines(RUN_SH) == RUN_SH_LINES


def test_action_never_calls_the_verifier():
    surfaces = [ACTION, RUN_SH, *_workflows()]
    hits = [str(path.relative_to(ROOT)) for path in surfaces if "verifier" in path.read_text()]
    assert hits == []


def _reporting_hits(text: str) -> list[str]:
    return [pattern.pattern for pattern in REPORTING if pattern.search(text)]


def _yaml_document(text: str) -> dict:
    """Parse a workflow or action document.

    PyYAML 1.1 loads a bare ``on:`` key as ``True``. Callers look up ``jobs`` and
    ``permissions`` by those string keys, and they do not read triggers with ``["on"]``.
    """
    loaded = yaml.safe_load(text)
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise TypeError("YAML document is not a mapping")
    return loaded


def _permissions_entries(text: str) -> list[tuple[str, object]]:
    """Top-level permissions, then each job's permissions, from the parsed document."""
    document = _yaml_document(text)
    entries: list[tuple[str, object]] = []
    if "permissions" in document:
        entries.append(("workflow", document["permissions"]))
    jobs = document.get("jobs")
    if not isinstance(jobs, dict):
        return entries
    for name, job in jobs.items():
        if isinstance(job, dict) and "permissions" in job:
            entries.append((str(name), job["permissions"]))
    return entries


def _job_permissions(job: str) -> object:
    """YAML-load the single permissions value in one job body."""
    found = [
        body["permissions"]
        for body in _yaml_document(job).values()
        if isinstance(body, dict) and "permissions" in body
    ]
    if len(found) != 1:
        raise AssertionError(f"expected one permissions block, found {found!r}")
    return found[0]


def _is_release_deploy_docs(path: Path, name: str) -> bool:
    """The jobs that may publish the manual: release.yml and manual-previews.yml deploy-docs."""
    return (
        path in (RELEASE_WORKFLOW, ROOT / ".github" / "workflows" / "manual-previews.yml")
        and name == "deploy-docs"
    )


def _pages_and_id_token_allowed(path: Path, name: str) -> bool:
    """pages: write and id-token: write are that one job's grants, not the name."""
    return _is_release_deploy_docs(path, name)


def _reporting_writes(
    value: object, *, allow_pages: bool = False, allow_id_token: bool = False
) -> list[str]:
    """Reporting writes, id-token: write, and write-all on one permissions value.

    ``pages: write`` and ``id-token: write`` are allowed only for release.yml's
    deploy-docs job. The exact mapping check rejects any other change there.
    """
    if value == "write-all":
        return ["write-all"]
    if not isinstance(value, dict):
        return []
    problems: list[str] = []
    for key, item in value.items():
        if item != "write":
            continue
        if key == "pages" and allow_pages:
            continue
        if key == "id-token" and allow_id_token:
            continue
        if key in _REPORTING_WRITE_KEYS or key == "id-token":
            problems.append(f"{key}: write")
    return problems


def _permission_problems(text: str, path: Path) -> list[str]:
    """Reporting writes in the parsed top-level and job permissions.

    Top-level permissions are refused in every file, including release.yml.
    Only ``.github/workflows/release.yml`` job ``deploy-docs`` may grant
    ``pages: write`` and ``id-token: write``, and only as the exact mapping.
    ``write-all`` is refused as a string or as the whole permissions value.
    """
    problems: list[str] = []
    for name, value in _permissions_entries(text):
        if name == "workflow":
            problems.extend(_reporting_writes(value))
            continue
        if _is_release_deploy_docs(path, name) and value != _DEPLOY_DOCS_PERMISSIONS:
            problems.append("deploy-docs permissions are not the manual deploy mapping")
        allowed = _pages_and_id_token_allowed(path, name)
        problems.extend(_reporting_writes(value, allow_pages=allowed, allow_id_token=allowed))
    return problems


def _reporting_text(path: Path, text: str) -> str:
    """Drop release.yml deploy-docs's known summary line and literal pages line.

    The same lines in any other file, including a job named deploy-docs, stay
    visible to the reporting scan.
    """
    if path in (
        RELEASE_WORKFLOW,
        ROOT / ".github" / "workflows" / "manual-previews.yml",
    ) and re.search(r"(?m)^  deploy-docs:\s*$", text):
        return _without_deploy_docs_allowance(text)
    return text


def _without_deploy_docs_allowance(text: str) -> str:
    """Drop the known summary line and the literal ``pages: write`` permission line.

    Any other ``GITHUB_STEP_SUMMARY`` line stays visible. Other permission
    spellings stay in the text scan; the YAML mapping check reads them.
    """
    job = _job(text, "deploy-docs")
    kept = [
        line
        for line in job.splitlines(keepends=True)
        if line.strip()
        not in {
            _STALE_DEPLOY_SUMMARY,
            "pages: write",
        }
    ]
    return text.replace(job, "".join(kept), 1)


def test_action_and_workflows_do_not_report():
    surfaces = [ACTION, RUN_SH, *_workflows()]
    hits = []
    for path in surfaces:
        text = path.read_text(encoding="utf-8")
        # Permissions are YAML, including quotes and comments. deploy-docs is
        # the one block allowed to grant pages: write, and only as the exact
        # mapping checked below. The text scan still sees reporting steps.
        if path.suffix == ".yml":
            assert _permission_problems(text, path) == [], path
        text = _reporting_text(path, text)
        for pattern in _reporting_hits(text):
            hits.append(f"{path.relative_to(ROOT)} matches {pattern}")
    assert hits == []
    exercise = _job(VERIFY_WORKFLOW.read_text(encoding="utf-8"), "exercise")
    assert "pull-requests: write" not in exercise
    assert "contents: read" in exercise
    assert "actions: read" in exercise
    assert "write" not in exercise

    release = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    job = _job(release, "deploy-docs")
    assert _job_permissions(job) == _DEPLOY_DOCS_PERMISSIONS
    summary_lines = [line.strip() for line in job.splitlines() if "GITHUB_STEP_SUMMARY" in line]
    assert summary_lines == [_STALE_DEPLOY_SUMMARY]
    assert _reporting_hits(_reporting_text(RELEASE_WORKFLOW, release)) == []
    for permission in ("pull-requests: write", "checks: write", "issues: write"):
        mutated_job = job.replace(
            "      pages: write\n",
            f"      pages: write\n      {permission}\n",
            1,
        )
        mutated = release.replace(job, mutated_job, 1)
        found = _reporting_hits(_reporting_text(RELEASE_WORKFLOW, mutated))
        assert permission.split(":", 1)[0] in " ".join(found), (permission, found)
    for snippet, token in (
        ("      - uses: actions/github-script@000\n", "github-script"),
        ("      - uses: dorny/test-reporter@000\n", "test-reporter"),
    ):
        mutated_job = job.replace("    steps:\n", f"    steps:\n{snippet}", 1)
        mutated = release.replace(job, mutated_job, 1)
        found = _reporting_hits(_reporting_text(RELEASE_WORKFLOW, mutated))
        assert any(token in hit for hit in found), (token, found)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param(
            "      id-token: write\n",
            "      id-token: write\n      contents: write # needed\n",
            id="contents-write-comment",
        ),
        pytest.param(
            "      id-token: write\n",
            "      id-token: write\n      actions: write  # cache\n",
            id="actions-write-comment",
        ),
        pytest.param(
            "      contents: read\n",
            "      contents: 'write'\n",
            id="contents-quoted-write",
        ),
        pytest.param(
            "      id-token: write\n",
            '      id-token: write\n      deployments: "write"\n',
            id="deployments-double-quoted-write",
        ),
    ],
)
def test_deploy_docs_permissions_reject_yaml_spellings(old: str, new: str):
    """Comments and quotes are permissions, which the old line regex ignored."""
    job = _job(RELEASE_WORKFLOW.read_text(encoding="utf-8"), "deploy-docs")
    assert old in job
    assert _job_permissions(job) == _DEPLOY_DOCS_PERMISSIONS
    assert _job_permissions(job.replace(old, new, 1)) != _DEPLOY_DOCS_PERMISSIONS


def test_deploy_docs_rejects_an_added_step_summary():
    release = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    job = _job(release, "deploy-docs")
    summary_lines = [line.strip() for line in job.splitlines() if "GITHUB_STEP_SUMMARY" in line]
    assert summary_lines == [_STALE_DEPLOY_SUMMARY]
    mutated_job = job.replace(
        "    steps:\n",
        '    steps:\n      - run: echo hi >> "$GITHUB_STEP_SUMMARY"\n',
        1,
    )
    mutated = release.replace(job, mutated_job, 1)
    found = _reporting_hits(_reporting_text(RELEASE_WORKFLOW, mutated))
    assert _STEP_SUMMARY.pattern in found, found


def _with_write_all(where: str) -> str:
    release = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    if where == "workflow-top":
        text = release.replace(
            "permissions:\n  contents: read\njobs:\n",
            "permissions: write-all\njobs:\n",
            1,
        )
        assert text != release
        return text
    if where == "build-manual":
        manual = _job(release, "build-manual")
        manual_write_all = manual.replace(
            "    permissions:\n      contents: read\n    outputs:\n",
            "    permissions: write-all\n    outputs:\n",
            1,
        )
        assert manual_write_all != manual
        return release.replace(manual, manual_write_all, 1)
    verify = VERIFY_WORKFLOW.read_text(encoding="utf-8")
    quoted = verify.replace(
        "  exercise:\n    permissions:\n      contents: read\n      actions: read\n",
        "  exercise:\n    permissions: 'write-all'\n",
        1,
    )
    assert quoted != verify
    return quoted


@pytest.mark.parametrize("where", ["workflow-top", "build-manual", "exercise-quoted"])
def test_write_all_is_refused(where: str):
    path = VERIFY_WORKFLOW if where == "exercise-quoted" else RELEASE_WORKFLOW
    assert "write-all" in _permission_problems(_with_write_all(where), path)


def _release_job(name: str) -> str:
    return _job(RELEASE_WORKFLOW.read_text(encoding="utf-8"), name)


@pytest.mark.parametrize(
    ("label", "source", "old", "new", "grant"),
    [
        pytest.param(
            "single-quoted",
            "build-manual",
            "    permissions:\n      contents: read\n    outputs:\n",
            "    permissions:\n      contents: read\n      pull-requests: 'write'\n    outputs:\n",
            "pull-requests: write",
            id="pull-requests-single-quoted",
        ),
        pytest.param(
            "double-quoted",
            "release",
            "    permissions:\n      contents: write\n",
            '    permissions:\n      contents: write\n      pull-requests: "write"\n',
            "pull-requests: write",
            id="pull-requests-double-quoted",
        ),
        pytest.param(
            "comment",
            "build-manual",
            "    permissions:\n      contents: read\n    outputs:\n",
            "    permissions:\n      contents: read\n      issues: write # x\n    outputs:\n",
            "issues: write",
            id="issues-write-comment",
        ),
        pytest.param(
            "workflow-top",
            "workflow",
            "permissions:\n  contents: read\njobs:\n",
            'permissions:\n  contents: read\n  checks: "write"\njobs:\n',
            "checks: write",
            id="top-level-quoted-checks",
        ),
        pytest.param(
            "statuses",
            "build-manual",
            "    permissions:\n      contents: read\n    outputs:\n",
            "    permissions:\n      contents: read\n      statuses: 'write'\n    outputs:\n",
            "statuses: write",
            id="statuses-quoted-write",
        ),
    ],
)
def test_yaml_permissions_refuse_quoted_and_commented_writes(
    label: str, source: str, old: str, new: str, grant: str
):
    """The old ``key: write`` line regex does not see quotes or a trailing comment."""
    del label
    if source == "workflow":
        text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
        assert old in text
        mutated = text.replace(old, new, 1)
    else:
        release = RELEASE_WORKFLOW.read_text(encoding="utf-8")
        job = _job(release, source)
        assert old in job
        mutated = release.replace(job, job.replace(old, new, 1), 1)
    assert grant in _permission_problems(mutated, RELEASE_WORKFLOW)


_PERMISSION_KEYS = {
    "plain": "permissions:",
    "double-quoted": '"permissions":',
    "single-quoted": "'permissions':",
    "spaced-colon": "permissions :",
}


def _verify_with_permissions_key(spelling: str, scope: str, grant: str) -> str:
    key = _PERMISSION_KEYS[spelling]
    text = VERIFY_WORKFLOW.read_text(encoding="utf-8")
    if grant == "write-all":
        top = f"{key} write-all\n"
        job = f"    {key} write-all\n"
    else:
        top = f"{key}\n  pull-requests: write\n"
        job = f"    {key}\n      pull-requests: write\n"
    if scope == "workflow-top":
        old = "permissions:\n  contents: read\n"
        assert old in text
        return text.replace(old, top, 1)
    old = "  verify:\n    runs-on: ubuntu-24.04\n"
    assert old in text
    return text.replace(old, "  verify:\n" + job + "    runs-on: ubuntu-24.04\n", 1)


@pytest.mark.parametrize("spelling", ["plain", "double-quoted", "single-quoted", "spaced-colon"])
@pytest.mark.parametrize("scope", ["workflow-top", "verify-job"])
@pytest.mark.parametrize("grant", ["write-all", "pull-requests"])
def test_permissions_key_spellings_are_refused(spelling: str, scope: str, grant: str):
    text = _verify_with_permissions_key(spelling, scope, grant)
    document = _yaml_document(text)
    if scope == "workflow-top":
        value = document["permissions"]
    else:
        value = document["jobs"]["verify"]["permissions"]
    if grant == "write-all":
        assert value == "write-all"
        assert "write-all" in _permission_problems(text, VERIFY_WORKFLOW)
    else:
        assert value["pull-requests"] == "write"
        assert "pull-requests: write" in _permission_problems(text, VERIFY_WORKFLOW)


def test_bare_on_does_not_hide_jobs_or_permissions():
    document = _yaml_document(VERIFY_WORKFLOW.read_text(encoding="utf-8"))
    assert True in document
    assert "on" not in document
    assert isinstance(document[True], dict)
    assert document["permissions"] == {"contents": "read"}
    assert "verify" in document["jobs"]
    assert _permission_problems(VERIFY_WORKFLOW.read_text(encoding="utf-8"), VERIFY_WORKFLOW) == []


def _with_scoped_grant(where: str, grant_line: str) -> tuple[str, Path]:
    if where == "verify-job":
        text = VERIFY_WORKFLOW.read_text(encoding="utf-8")
        if not text.endswith("\n"):
            text += "\n"
        text += f"  deploy-docs:\n    runs-on: ubuntu-24.04\n    permissions:\n      {grant_line}\n"
        return text, VERIFY_WORKFLOW
    if where == "manual-job":
        text = MANUAL_WORKFLOW.read_text(encoding="utf-8")
        text = text.replace("  manual:\n", "  deploy-docs:\n", 1)
        old = "    permissions:\n      contents: read\n"
        assert old in text
        text = text.replace(old, f"    permissions:\n      contents: read\n      {grant_line}\n", 1)
        return text, MANUAL_WORKFLOW
    release = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    old = "    permissions:\n      contents: read\n    outputs:\n"
    assert old in release
    text = release.replace(
        old, f"    permissions:\n      contents: read\n      {grant_line}\n    outputs:\n", 1
    )
    return text, RELEASE_WORKFLOW


@pytest.mark.parametrize(
    ("where", "grant_line", "grant"),
    [
        ("verify-job", "pages: 'write'", "pages: write"),
        ("manual-job", 'pages: "write"', "pages: write"),
        ("build-manual", "pages: 'write'", "pages: write"),
        ("verify-job", "id-token: 'write'", "id-token: write"),
        ("manual-job", 'id-token: "write"', "id-token: write"),
        ("build-manual", "id-token: 'write'", "id-token: write"),
    ],
)
def test_pages_and_id_token_writes_stay_on_release_deploy_docs(
    where: str, grant_line: str, grant: str
):
    text, path = _with_scoped_grant(where, grant_line)
    assert grant in _permission_problems(text, path)


def test_step_summary_outside_release_deploy_docs_is_refused():
    text = VERIFY_WORKFLOW.read_text(encoding="utf-8")
    if not text.endswith("\n"):
        text += "\n"
    text += (
        "  deploy-docs:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: |\n"
        f"          {_STALE_DEPLOY_SUMMARY}\n"
    )
    scanned = _reporting_text(VERIFY_WORKFLOW, text)
    assert _STEP_SUMMARY.pattern in _reporting_hits(scanned)


def test_deploy_docs_exact_mapping_rejects_contents_write():
    job = _release_job("deploy-docs")
    assert _job_permissions(job) == _DEPLOY_DOCS_PERMISSIONS
    mutated = job.replace(
        "      id-token: write\n",
        "      id-token: write\n      contents: write\n",
        1,
    )
    assert _job_permissions(mutated) != _DEPLOY_DOCS_PERMISSIONS


def _dependency_specs(text: str) -> dict[str, list[str]]:
    """Map each project dependency name to its specifier text, version numbers aside."""
    document = tomllib.loads(text)
    specs: dict[str, list[str]] = {}
    for requirement in document["project"]["dependencies"]:
        body = requirement.split(";", 1)[0].strip()
        name = _REQUIREMENT_NAME.match(body)
        assert name, requirement
        specs.setdefault(name.group(0), []).append(body[name.end() :].strip())
    return specs


def test_dependency_floors_are_minimums():
    """Each runtime package is one >= floor, with no pin or upper bound.

    The version number is not asserted, so a Renovate floor bump still passes.
    """
    specs = _dependency_specs(PYPROJECT.read_text(encoding="utf-8"))
    for name in _FLOORED:
        assert name in specs, name
        assert len(specs[name]) == 1, specs[name]
        spec = specs[name][0]
        assert spec.startswith(">="), spec
        assert "==" not in spec, spec
        assert "<" not in spec, spec
        assert "," not in spec, spec


def test_run_sh_forwards_load_and_optional_flags(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_TARGET"] = "Living-Proof-Labs/report-action#15"
    env["INPUT_WORKFLOW"] = "verify.yml"
    env["INPUT_PREFIX"] = "golden-results"
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [
        [
            "results-github-actions",
            "load",
            "Living-Proof-Labs/report-action#15",
            "--workflow",
            "verify.yml",
            "--prefix",
            "golden-results",
            "--output",
            str(tmp_path / "livingproof-report-results"),
        ]
    ]

    capture.unlink()
    env["INPUT_WORKFLOW"] = ""
    env["INPUT_PREFIX"] = ""
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [
        [
            "results-github-actions",
            "load",
            "Living-Proof-Labs/report-action#15",
            "--output",
            str(tmp_path / "livingproof-report-results"),
        ]
    ]


def test_run_sh_installs_exact_versions_before_pull(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_TARGET"] = "Living-Proof-Labs/report-action"
    env["INPUT_WORKFLOW"] = "verify.yml"
    env["INPUT_PREFIX"] = "livingproof-results-"
    env["INPUT_LIMIT"] = "20"
    env["INPUT_RESULTS_GITHUB_ACTIONS_VERSION"] = "4.2.0"
    env["INPUT_REPORTER_VERSION"] = "5.0.0"
    env["INPUT_RESULTS_VERSION"] = "4.2.1"
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [
        [
            "install",
            "livingproof-results-github-actions=4.2.0",
            "livingproof-reporter=5.0.0",
            "livingproof-results=4.2.1",
        ],
        [
            "results-github-actions",
            "load",
            "Living-Proof-Labs/report-action",
            "--workflow",
            "verify.yml",
            "--prefix",
            "livingproof-results-",
            "--limit",
            "20",
            "--output",
            str(tmp_path / "livingproof-report-results"),
        ],
    ]


def test_run_sh_defaults_workflow_and_prefix_for_current_repository(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["GITHUB_REPOSITORY"] = "Living-Proof-Labs/verification-report-template"
    env["GITHUB_WORKFLOW_REF"] = (
        "Living-Proof-Labs/verification-report-template/.github/workflows/"
        "verify-and-report.yml@refs/heads/main"
    )
    env["INPUT_TARGET"] = "Living-Proof-Labs/verification-report-template"
    env["INPUT_WORKFLOW"] = ""
    env["INPUT_PREFIX"] = ""
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [
        [
            "results-github-actions",
            "load",
            "Living-Proof-Labs/verification-report-template",
            "--workflow",
            "verify-and-report.yml",
            "--prefix",
            "livingproof-results-",
            "--output",
            str(tmp_path / "livingproof-report-results"),
        ]
    ]


def test_run_sh_explicit_workflow_and_prefix_override_defaults(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["GITHUB_REPOSITORY"] = "Living-Proof-Labs/report-action"
    env["GITHUB_WORKFLOW_REF"] = (
        "Living-Proof-Labs/report-action/.github/workflows/verify.yml@refs/heads/main"
    )
    env["INPUT_TARGET"] = "Living-Proof-Labs/report-action"
    env["INPUT_WORKFLOW"] = "custom.yml"
    env["INPUT_PREFIX"] = "golden-results-"
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [
        [
            "results-github-actions",
            "load",
            "Living-Proof-Labs/report-action",
            "--workflow",
            "custom.yml",
            "--prefix",
            "golden-results-",
            "--output",
            str(tmp_path / "livingproof-report-results"),
        ]
    ]


def test_run_sh_leaves_cross_repo_and_artifact_targets_unchanged(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["GITHUB_REPOSITORY"] = "Living-Proof-Labs/report-action"
    env["GITHUB_WORKFLOW_REF"] = (
        "Living-Proof-Labs/report-action/.github/workflows/verify.yml@refs/heads/main"
    )
    env["INPUT_WORKFLOW"] = ""
    env["INPUT_PREFIX"] = ""

    env["INPUT_TARGET"] = "Living-Proof-Labs/other-repo"
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [
        [
            "results-github-actions",
            "load",
            "Living-Proof-Labs/other-repo",
            "--output",
            str(tmp_path / "livingproof-report-results"),
        ]
    ]

    capture.unlink()
    env["INPUT_TARGET"] = "Living-Proof-Labs/report-action#15"
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [
        [
            "results-github-actions",
            "load",
            "Living-Proof-Labs/report-action#15",
            "--output",
            str(tmp_path / "livingproof-report-results"),
        ]
    ]


def test_run_sh_container_forwards_github_context(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    (bin_dir / "docker").write_text(
        "#!/bin/sh\n"
        'printf \'%s\\n\' "$@" >> "$CAPTURE_ARGS"\n'
        "printf -- '---\\n' >> \"$CAPTURE_ARGS\"\n",
        encoding="utf-8",
    )
    (bin_dir / "docker").chmod(0o755)
    env = _base_env(tmp_path, bin_dir)
    env["GITHUB_REPOSITORY"] = "Living-Proof-Labs/report-action"
    env["GITHUB_WORKFLOW_REF"] = (
        "Living-Proof-Labs/report-action/.github/workflows/verify.yml@refs/heads/main"
    )
    env["INPUT_TARGET"] = "Living-Proof-Labs/report-action"
    env["INPUT_IMAGE"] = "ghcr.io/living-proof-labs/livingproof"
    env["INPUT_IMAGE_VERSION"] = "17.0.15"
    env["INPUT_OUTPUT"] = str(tmp_path / "publish")
    completed = _run("container", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    invocations = _invocations(capture)
    assert len(invocations) == 1
    docker_args = invocations[0]
    assert "GITHUB_REPOSITORY=Living-Proof-Labs/report-action" in docker_args
    assert (
        "GITHUB_WORKFLOW_REF="
        "Living-Proof-Labs/report-action/.github/workflows/verify.yml@refs/heads/main"
    ) in docker_args


def test_assemble_targets_the_caller_output(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    results = tmp_path / "livingproof-report-results"
    results.mkdir()
    publish = tmp_path / "publish"
    env["INPUT_OUTPUT"] = str(publish)
    completed = _run("assemble", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [
        [
            "report",
            "assemble",
            "--results-dir",
            str(results),
            "--output",
            str(publish),
        ]
    ]
    assert list(tmp_path.glob("livingproof-assemble.*")) == []


def _assert_robot_object(robot: object) -> None:
    """provenance.robot is an object with a required name, not a string."""
    assert isinstance(robot, dict)
    assert _ROBOT_NAME.fullmatch(robot["name"])
    if "distribution" in robot:
        assert isinstance(robot["distribution"], str) and robot["distribution"]


def test_golden_provenance_robot_is_an_object(tmp_path):
    dest = tmp_path / "golden"
    livingproof_results.copy_golden(dest)
    run_files = sorted((dest / "runs").glob("*/run.json"))
    assert run_files
    for run_file in run_files:
        document = json.loads(run_file.read_text(encoding="utf-8"))
        _assert_robot_object(document["provenance"]["robot"])


def test_golden_runs_use_the_self_describing_layout(tmp_path):
    """The exercise stage action (results-github-actions v4) only accepts this layout.

    Artifacts describe themselves and name a producer, evaluators carry a title and
    no artifact list, and nothing sits under trials/<trial>/.
    """
    dest = tmp_path / "golden"
    livingproof_results.copy_golden(dest)
    run_dirs = sorted(path.parent for path in (dest / "runs").glob("*/run.json"))
    assert run_dirs
    for run_dir in run_dirs:
        document = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        assert not (run_dir / "trials").exists()
        evaluator_ids = set()
        for evaluator in document["evaluators"]:
            assert evaluator["title"]
            assert "artifacts" not in evaluator
            evaluator_ids.add(evaluator["id"])
            assert (run_dir / "evaluators" / evaluator["id"] / "result.json").is_file()
        assert document["artifacts"]
        for artifact in document["artifacts"]:
            assert not {"id", "trial", "evaluator"} & artifact.keys(), artifact
            assert artifact["title"] and artifact["description"] and artifact["producer"]
            path = run_dir / artifact["path"]
            assert path.stat().st_size == artifact["size_bytes"]
            assert hashlib.sha256(path.read_bytes()).hexdigest() == artifact["sha256"]


def test_assemble_writes_the_golden_report_into_empty_and_missing_outputs(tmp_path):
    env = _base_env(tmp_path)
    livingproof_results.copy_golden(tmp_path / "livingproof-report-results")
    empty = tmp_path / "empty-publish"
    empty.mkdir()
    missing = tmp_path / "missing-publish"
    publishes = []
    for publish in (empty, missing):
        env["INPUT_OUTPUT"] = str(publish)
        completed = _run("assemble", env, tmp_path)
        assert completed.returncode == 0, completed.stderr + completed.stdout
        publishes.append(publish)
    run_id = livingproof_results.GOLDEN_RUN_ID
    for publish in publishes:
        assert (publish / "index.html").is_file()
        assert (publish / "index.json").is_file()
        assert (publish / "runs" / run_id / "run.json").is_file()
        assert (publish / ".nojekyll").read_bytes() == b""
        index = json.loads((publish / "index.json").read_text(encoding="utf-8"))
        assert run_id in [entry["id"] for entry in index["runs"]]
        assert os.access(publish / "index.html", os.R_OK)
        assert os.access(publish / "index.json", os.R_OK)
        assert os.access(publish / ".nojekyll", os.R_OK)
    assert list(tmp_path.glob("livingproof-assemble.*")) == []


def test_assemble_accepts_nojekyll_only_and_a_previous_assemble(tmp_path):
    env = _base_env(tmp_path)
    livingproof_results.copy_golden(tmp_path / "livingproof-report-results")
    publish = tmp_path / "publish"
    publish.mkdir()
    (publish / ".nojekyll").write_bytes(b"")
    env["INPUT_OUTPUT"] = str(publish)
    first = _run("assemble", env, tmp_path)
    assert first.returncode == 0, first.stderr + first.stdout
    run_id = livingproof_results.GOLDEN_RUN_ID
    assert (publish / "index.html").is_file()
    assert (publish / "runs" / run_id / "run.json").is_file()
    assert (publish / ".nojekyll").read_bytes() == b""
    second = _run("assemble", env, tmp_path)
    assert second.returncode == 0, second.stderr + second.stdout
    assert (publish / ".nojekyll").read_bytes() == b""
    assert (publish / "runs" / run_id / "run.json").is_file()
    assert list(tmp_path.glob("livingproof-assemble.*")) == []


def test_assemble_refuses_a_stray_file_and_leaves_output_unchanged(tmp_path):
    env = _base_env(tmp_path)
    publish = tmp_path / "publish"
    stale = publish / "runs" / "stale-run"
    stale.mkdir(parents=True)
    (stale / "run.json").write_text('{"id": "stale"}\n', encoding="utf-8")
    (publish / "old.txt").write_text("leave me\n", encoding="utf-8")
    before = _tree_fingerprint(publish)
    livingproof_results.copy_golden(tmp_path / "livingproof-report-results")
    env["INPUT_OUTPUT"] = str(publish)
    completed = _run("assemble", env, tmp_path)
    assert completed.returncode != 0
    assert _tree_fingerprint(publish) == before
    assert (publish / "old.txt").read_text(encoding="utf-8") == "leave me\n"
    assert (stale / "run.json").read_text(encoding="utf-8") == '{"id": "stale"}\n'
    assert not (publish / "index.html").exists()
    assert not (publish / ".nojekyll").exists()
    assert list(tmp_path.glob("livingproof-assemble.*")) == []
    leftovers = [
        path.name
        for path in tmp_path.iterdir()
        if ".assemble-" in path.name or ".replaced-" in path.name
    ]
    assert leftovers == []


def test_assemble_refuses_an_empty_output_before_running(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_OUTPUT"] = ""
    completed = _run("assemble", env, tmp_path)
    assert completed.returncode != 0
    assert "output is empty" in completed.stderr
    assert "exists and is not empty" not in completed.stderr
    assert not capture.exists()


def test_assemble_refuses_a_file_output(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    target = tmp_path / "out"
    target.write_text("keep\n", encoding="utf-8")
    env["INPUT_OUTPUT"] = str(target)
    completed = _run("assemble", env, tmp_path)
    assert completed.returncode != 0
    assert f"output {target} is a file" in completed.stderr
    assert "exists and is not empty" not in completed.stderr
    assert "is a symlink" not in completed.stderr
    assert target.read_text(encoding="utf-8") == "keep\n"
    assert not capture.exists()


def test_assemble_refuses_a_symlink_output(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    empty = tmp_path / "empty"
    empty.mkdir()
    linked = tmp_path / "linked"
    linked.symlink_to(empty, target_is_directory=True)
    dangling = tmp_path / "dangling"
    dangling.symlink_to(tmp_path / "missing")
    for link in (linked, dangling):
        env["INPUT_OUTPUT"] = str(link)
        completed = _run("assemble", env, tmp_path)
        assert completed.returncode != 0, link
        assert f"output {link} is a symlink" in completed.stderr
        assert "exists and is not empty" not in completed.stderr
        assert "is a file" not in completed.stderr
    assert list(empty.iterdir()) == []
    assert not capture.exists()


def test_owner_can_read_the_report_under_a_private_umask(tmp_path):
    env = _base_env(tmp_path)
    publish = tmp_path / "publish"
    env["INPUT_OUTPUT"] = str(publish)
    livingproof_results.copy_golden(tmp_path / "livingproof-report-results")
    previous = os.umask(0o077)
    try:
        completed = _run("assemble", env, tmp_path)
    finally:
        os.umask(previous)
    assert completed.returncode == 0, completed.stderr + completed.stdout
    run_id = livingproof_results.GOLDEN_RUN_ID
    for path in (
        publish,
        publish / "runs",
        publish / "runs" / run_id,
        publish / "index.html",
        publish / "index.json",
        publish / ".nojekyll",
    ):
        assert os.access(path, os.R_OK), path
    assert (publish / ".nojekyll").read_bytes() == b""


def test_assemble_accepts_an_output_whose_name_starts_with_a_dash(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_OUTPUT"] = "-site"
    results = tmp_path / "livingproof-report-results"
    results.mkdir()
    completed = _run("assemble", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [
        [
            "report",
            "assemble",
            "--results-dir",
            str(results),
            "--output",
            "-site",
        ]
    ]


def test_readme_states_the_skeleton_and_what_is_planned():
    text = README.read_text(encoding="utf-8")
    assert "livingproof results-github-actions load" in text
    assert "livingproof report assemble" in text
    assert "actions/upload-artifact" in text
    assert "Pages deploy" in text
    assert "schedule" in text.lower()
    assert "actions: read" in text
    assert "GH_TOKEN" in text
    assert "github.token" in text
    assert "target" in text
    assert "workflow" in text
    assert "prefix" in text
    assert "packages" in text
    assert "`NAME=VERSION`" in text
    assert "output" in text
    assert ".nojekyll" in text
    assert "RUNNER_TEMP" in text
    assert "mktemp" not in text
    assert "pull-requests: write" in text
    assert "Living-Proof-Labs/report-action@<ref>" in text
    assert "uses: ./" not in text
    assert "uv tool install" in text
    assert "astral-sh/setup-uv@" in text
    assert 'echo "$HOME/.local/bin" >> "$GITHUB_PATH"' in text
    assert "An empty output string is refused" in text
    assert "A file is refused, and a symlink is refused." in text
    assert "stray file" in text
    assert "exists and is not empty" not in text
    assert "publish copy" not in text.lower()
    assert "until a release" not in text.lower()
    assert "https://github.com/Living-Proof-Labs/livingproof-reporter/pull/23" in text
    assert "may allow" not in text
    assert "when uv is missing" not in text
    assert "whenever `Taskfile.yml` is present" in text
    run_sh = RUN_SH.read_text(encoding="utf-8")
    assert "may allow" not in run_sh
    assert "mktemp" not in run_sh
    assert "chmod" not in run_sh


def test_packages_input_is_optional_and_pinned_by_name_version():
    action = yaml.safe_load(ACTION.read_text(encoding="utf-8"))
    packages = action["inputs"]["packages"]
    assert packages["required"] is False
    assert packages["default"] == ""
    assert "NAME=VERSION" in packages["description"]
    assert "livingproof install" in packages["description"]


def test_run_sh_installs_packages_with_exact_versions(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_TARGET"] = "Living-Proof-Labs/report-action#15"
    env["INPUT_REPORTER_VERSION"] = "5.5.0"
    env["INPUT_PACKAGES"] = "example-evaluator-view=1.2.3  other-view=4.5.6"
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [
        [
            "install",
            "livingproof-reporter=5.5.0",
            "example-evaluator-view=1.2.3",
            "other-view=4.5.6",
        ],
        [
            "results-github-actions",
            "load",
            "Living-Proof-Labs/report-action#15",
            "--output",
            str(tmp_path / "livingproof-report-results"),
        ],
    ]


def test_run_sh_packages_supports_multiline_and_crlf_input(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_TARGET"] = "Living-Proof-Labs/report-action#15"
    env["INPUT_PACKAGES"] = "\r\n  example-evaluator-view=1.2.3\r\n  other-view=4.5.6\r\n"
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture)[0] == [
        "install",
        "example-evaluator-view=1.2.3",
        "other-view=4.5.6",
    ]


@pytest.mark.parametrize("value", [None, "", "   \r\n\t "])
def test_run_sh_skips_install_when_packages_is_empty_or_whitespace(tmp_path, value):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_TARGET"] = "Living-Proof-Labs/report-action#15"
    if value is not None:
        env["INPUT_PACKAGES"] = value
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [
        [
            "results-github-actions",
            "load",
            "Living-Proof-Labs/report-action#15",
            "--output",
            str(tmp_path / "livingproof-report-results"),
        ]
    ]


def test_run_sh_packages_does_not_glob_expand(tmp_path):
    (tmp_path / "pkg-a=1.0.0").write_text("x", encoding="utf-8")
    (tmp_path / "pkg-b=1.0.0").write_text("y", encoding="utf-8")
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_TARGET"] = "Living-Proof-Labs/report-action#15"
    env["INPUT_PACKAGES"] = "pkg-*=1.0.0"
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture)[0] == ["install", "pkg-*=1.0.0"]


@pytest.mark.parametrize(
    "bad_spec",
    [
        "example-evaluator-view",
        "=1.0.0",
        "example-evaluator-view=",
        "--index-url=https://example.invalid/simple",
        "-e",
        "good-pkg=1.0.0 unpinned-pkg",
    ],
)
def test_run_sh_packages_refuses_unpinned_or_option_specs(tmp_path, bad_spec):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_TARGET"] = "Living-Proof-Labs/report-action#15"
    env["INPUT_PACKAGES"] = bad_spec
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 1
    assert "package spec must be NAME=VERSION:" in completed.stderr
    assert not capture.exists()


def test_run_sh_install_failure_stops_before_load(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    capture = tmp_path / "args"
    (bin_dir / "livingproof").write_text(
        "#!/bin/sh\n"
        'printf \'%s\\n\' "$@" >> "$CAPTURE_ARGS"\n'
        "printf -- '---\\n' >> \"$CAPTURE_ARGS\"\n"
        'if [ "$1" = "install" ]; then echo "install failed" >&2; exit 1; fi\n',
        encoding="utf-8",
    )
    (bin_dir / "livingproof").chmod(0o755)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_TARGET"] = "Living-Proof-Labs/report-action#15"
    env["INPUT_PACKAGES"] = "example-evaluator-view=1.2.3"
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 1
    assert "install failed" in completed.stderr
    assert _invocations(capture) == [["install", "example-evaluator-view=1.2.3"]]


def test_run_sh_container_forwards_packages(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    (bin_dir / "docker").write_text(
        '#!/bin/sh\nprintf \'%s\\0\' "$@" > "$CAPTURE_ARGS"\n',
        encoding="utf-8",
    )
    (bin_dir / "docker").chmod(0o755)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_TARGET"] = "Living-Proof-Labs/report-action#15"
    env["INPUT_IMAGE"] = "ghcr.io/living-proof-labs/livingproof"
    env["INPUT_IMAGE_VERSION"] = "17.0.15"
    env["INPUT_PACKAGES"] = "example-evaluator-view=1.2.3\nother-view=4.5.6"
    env["INPUT_OUTPUT"] = str(tmp_path / "publish")
    completed = _run("container", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    raw_args = capture.read_bytes().split(b"\0")[:-1]
    docker_args = [arg.decode("utf-8") for arg in raw_args]
    assert "INPUT_PACKAGES=example-evaluator-view=1.2.3\nother-view=4.5.6" in docker_args


def test_action_and_docs_never_name_a_specific_evaluator():
    surfaces = [ACTION, RUN_SH, PYPROJECT, README, *sorted((ROOT / "docs").glob("*.md"))]
    forbidden = ("livingproof-evaluator-mcp", "ai-agent")
    hits = [
        f"{path.relative_to(ROOT)} names {term}"
        for path in surfaces
        for term in forbidden
        if term in path.read_text(encoding="utf-8")
    ]
    assert hits == []


def test_artifact_name_is_optional_and_only_used_by_upload_artifact():
    text = ACTION.read_text(encoding="utf-8")
    action = yaml.safe_load(text)
    artifact_name = action["inputs"]["artifact-name"]
    assert artifact_name["required"] is False
    assert artifact_name["default"] == ""
    upload = next(step for step in action["runs"]["steps"] if step["id"] == "upload")
    assert upload["with"]["name"] == (
        "${{ inputs.artifact-name || "
        "format('livingproof-report-{0}-{1}', github.run_id, github.run_attempt) }}"
    )
    assert text.count("inputs.artifact-name") == 1


def test_bytecode_stays_untracked():
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "__pycache__/" in gitignore
    assert "*.pyc" in gitignore
    tracked = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
        check=True,
        capture_output=True,
    ).stdout
    bad = [
        name.decode()
        for name in tracked.split(b"\0")
        if name.endswith(b".pyc") or b"__pycache__/" in name
    ]
    assert bad == []


def test_run_sh_forwards_include_workflow_dispatch(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_TARGET"] = "Living-Proof-Labs/livingproof-sim-gazebo"
    env["INPUT_WORKFLOW"] = "scenarios.yml"
    env["INPUT_INCLUDE_WORKFLOW_DISPATCH"] = "true"
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [
        [
            "results-github-actions",
            "load",
            "Living-Proof-Labs/livingproof-sim-gazebo",
            "--workflow",
            "scenarios.yml",
            "--include-workflow-dispatch",
            "--output",
            str(tmp_path / "livingproof-report-results"),
        ]
    ]


def test_run_sh_supports_local_results_dir_and_rebuild_index(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    local_results = tmp_path / "merged-results"
    local_results.mkdir()
    publish = tmp_path / "publish"
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_RESULTS_DIR"] = str(local_results)
    env["INPUT_REBUILD_INDEX"] = "true"
    env["INPUT_OUTPUT"] = str(publish)
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [["results", "index", "rebuild", "--store", str(local_results)]]

    capture.unlink()
    completed = _run("assemble", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert _invocations(capture) == [
        ["report", "assemble", "--results-dir", str(local_results), "--output", str(publish)]
    ]


def test_run_sh_local_results_dir_without_rebuild_skips_pull_commands(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    local_results = tmp_path / "merged-results"
    local_results.mkdir()
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_RESULTS_DIR"] = str(local_results)
    env["INPUT_REBUILD_INDEX"] = "false"
    completed = _run("pull", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert not capture.exists()


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"INPUT_TARGET": "", "INPUT_RESULTS_DIR": ""}, "provide target or results-dir"),
        (
            {"INPUT_TARGET": "o/r", "INPUT_RESULTS_DIR": "DIR"},
            "provide either target or results-dir, not both",
        ),
        (
            {"INPUT_RESULTS_DIR": "DIR", "INPUT_WORKFLOW": "scenarios.yml"},
            "only apply when target is set",
        ),
        (
            {"INPUT_RESULTS_DIR": "DIR", "INPUT_INCLUDE_WORKFLOW_DISPATCH": "true"},
            "only apply when target is set",
        ),
        (
            {"INPUT_TARGET": "o/r", "INPUT_REBUILD_INDEX": "true"},
            "rebuild-index only applies when results-dir is set",
        ),
        (
            {"INPUT_TARGET": "o/r", "INPUT_REBUILD_INDEX": "yes"},
            "rebuild-index must be true or false",
        ),
        (
            {"INPUT_TARGET": "o/r", "INPUT_INCLUDE_WORKFLOW_DISPATCH": "yes"},
            "include-workflow-dispatch must be true or false",
        ),
        (
            {"INPUT_RESULTS_DIR": "MISSING"},
            "is not an existing directory",
        ),
        (
            {"INPUT_RESULTS_DIR": "LINK"},
            "contains symlink component",
        ),
        (
            {"INPUT_RESULTS_DIR": "LINK_SLASH"},
            "contains symlink component",
        ),
        (
            {"INPUT_RESULTS_DIR": "PARENT_LINK"},
            "contains symlink component",
        ),
        (
            {"INPUT_RESULTS_DIR": "DOTDOT"},
            "must not contain parent segments",
        ),
    ],
)
def test_run_sh_rejects_invalid_target_and_results_dir_inputs(tmp_path, overrides, expected):
    bin_dir, capture = _fake_livingproof(tmp_path)
    real_dir = tmp_path / "real-results"
    real_dir.mkdir()
    nested = real_dir / "nested"
    nested.mkdir()
    link_dir = tmp_path / "link-results"
    link_dir.symlink_to(real_dir)
    env = _base_env(tmp_path, bin_dir)
    mapping = {
        "DIR": str(real_dir),
        "MISSING": str(tmp_path / "missing"),
        "LINK": str(link_dir),
        "LINK_SLASH": f"{link_dir}/",
        "PARENT_LINK": str(link_dir / "nested"),
        "DOTDOT": str(nested / ".."),
    }
    for key, value in overrides.items():
        env[key] = mapping.get(value, value)
    completed = _run("pull", env, tmp_path)
    assert completed.returncode != 0
    assert expected in completed.stderr
    assert not capture.exists()


def test_run_sh_assemble_rejects_symlink_results_dir(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    real_dir = tmp_path / "real-results"
    real_dir.mkdir()
    link_dir = tmp_path / "link-results"
    link_dir.symlink_to(real_dir)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_RESULTS_DIR"] = f"{link_dir}/"
    env["INPUT_OUTPUT"] = str(tmp_path / "publish")
    completed = _run("assemble", env, tmp_path)
    assert completed.returncode != 0
    assert "contains symlink component" in completed.stderr
    assert not capture.exists()


def test_run_sh_container_mounts_external_results_dir_and_forwards_flags(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    (bin_dir / "docker").write_text(
        "#!/bin/sh\n"
        'printf \'%s\\n\' "$@" >> "$CAPTURE_ARGS"\n'
        "printf -- '---\\n' >> \"$CAPTURE_ARGS\"\n",
        encoding="utf-8",
    )
    (bin_dir / "docker").chmod(0o755)
    runner_tmp = tmp_path / "runner-tmp"
    runner_tmp.mkdir()
    external_results = tmp_path / "external-results"
    external_results.mkdir()
    external_out = tmp_path / "external-out" / "report"

    env = _base_env(tmp_path, bin_dir)
    env["RUNNER_TEMP"] = str(runner_tmp)
    env["INPUT_RESULTS_DIR"] = f"{external_results}/"
    env["INPUT_REBUILD_INDEX"] = "true"
    env["INPUT_IMAGE"] = "ghcr.io/living-proof-labs/livingproof"
    env["INPUT_OUTPUT"] = str(external_out)
    completed = _run("container", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    docker_args = _invocations(capture)[0]
    assert docker_args[docker_args.index("--user") + 1] == "0"
    assert f"{external_results}:{external_results}" in docker_args
    assert f"INPUT_RESULTS_DIR={external_results}" in docker_args
    assert "INPUT_REBUILD_INDEX=true" in docker_args
    assert "status=0;" in docker_args[-1]
    assert 'chown -hR -- "$HOST_UID:$HOST_GID" "$INPUT_OUTPUT"' in docker_args[-1]
    assert 'chown -h -- "$HOST_UID:$HOST_GID" "$INPUT_RESULTS_DIR/index.json"' in docker_args[-1]
    assert 'exit "$status"' in docker_args[-1]

    capture.unlink()
    env["INPUT_REBUILD_INDEX"] = "false"
    completed = _run("container", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    docker_args = _invocations(capture)[0]
    assert f"{external_results}:{external_results}:ro" in docker_args
    assert "index.json" not in docker_args[-1]

    # results-dir inside RUNNER_TEMP stays read-only when rebuild-index is false.
    capture.unlink()
    inner_results = runner_tmp / "merged"
    inner_results.mkdir()
    env["INPUT_RESULTS_DIR"] = str(inner_results)
    env["INPUT_REBUILD_INDEX"] = "false"
    completed = _run("container", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    docker_args = _invocations(capture)[0]
    assert f"{inner_results}:{inner_results}:ro" in docker_args

    # Avoid duplicate -v mount when results-dir equals RUNNER_TEMP itself.
    capture.unlink()
    env["INPUT_RESULTS_DIR"] = str(runner_tmp)
    env["INPUT_REBUILD_INDEX"] = "false"
    completed = _run("container", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    docker_args = _invocations(capture)[0]
    assert f"{runner_tmp}:{runner_tmp}:ro" not in docker_args
    assert docker_args.count(f"{runner_tmp}:{runner_tmp}") == 1

    # Avoid duplicate -v mount when output sits directly inside results-dir.
    capture.unlink()
    env["INPUT_RESULTS_DIR"] = str(external_results)
    env["INPUT_OUTPUT"] = str(external_results / "report")
    env["INPUT_REBUILD_INDEX"] = "true"
    completed = _run("container", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    docker_args = _invocations(capture)[0]
    assert docker_args.count(f"{external_results}:{external_results}") == 1

    # Relative results-dir is rejected in container mode.
    rel_dir = tmp_path / "rel-results"
    rel_dir.mkdir()
    capture.unlink()
    env["INPUT_RESULTS_DIR"] = "rel-results"
    completed = _run("container", env, tmp_path)
    assert completed.returncode != 0
    assert "must be an absolute path in container mode" in completed.stderr
    assert not capture.exists()
