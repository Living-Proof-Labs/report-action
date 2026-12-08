# SPDX-License-Identifier: Apache-2.0
"""Guards for the thin report action. Each test fails when its guard is removed."""

import hashlib
import json
import os
import re
import stat
import subprocess
import tomllib
from pathlib import Path

import livingproof_results

ROOT = Path(__file__).resolve().parents[1]
RUN_SH = ROOT / "run.sh"
ACTION = ROOT / "action.yml"
README = ROOT / "README.md"
VERIFY_WORKFLOW = ROOT / ".github" / "workflows" / "verify.yml"
RELEASE_WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
PYPROJECT = ROOT / "pyproject.toml"

# Same surfaces verify-action refuses. contents: write on the release job is
# the semantic-release workflow and is not in this list.
REPORTING = (
    re.compile(r"pull-requests:\s*write"),
    re.compile(r"checks:\s*write"),
    re.compile(r"pages:\s*write"),
    re.compile(r"issues:\s*write"),
    re.compile(r"GITHUB_STEP_SUMMARY"),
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

# Stripped run.sh lines. Assemble's --output is the fresh directory. The only
# extra commands refuse a non-empty publish folder, copy into an empty one,
# add .nojekyll, and make the tree readable.
RUN_SH_LINES = [
    "set -euo pipefail",
    'mode="${1:?usage: run.sh pull|assemble}"',
    'tmp="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"',
    'results_dir="$tmp/livingproof-report-results"',
    'case "$mode" in',
    "pull)",
    'args=(results-github-actions load "$INPUT_TARGET")',
    'if [[ -n "${INPUT_WORKFLOW:-}" ]]; then',
    'args+=(--workflow "$INPUT_WORKFLOW")',
    "fi",
    'if [[ -n "${INPUT_PREFIX:-}" ]]; then',
    'args+=(--prefix "$INPUT_PREFIX")',
    "fi",
    'args+=(--output "$results_dir")',
    'livingproof "${args[@]}"',
    ";;",
    "assemble)",
    'if [[ -e "$INPUT_OUTPUT" || -L "$INPUT_OUTPUT" ]]; then',
    'if [[ -L "$INPUT_OUTPUT" || ! -d "$INPUT_OUTPUT" ]]; then',
    "printf 'output %s exists and is not empty\\n' \"$INPUT_OUTPUT\" >&2",
    "exit 1",
    "fi",
    "shopt -s nullglob dotglob",
    'entries=("$INPUT_OUTPUT"/*)',
    "shopt -u nullglob dotglob",
    "if (( ${#entries[@]} > 0 )); then",
    "printf 'output %s exists and is not empty\\n' \"$INPUT_OUTPUT\" >&2",
    "exit 1",
    "fi",
    "fi",
    'assemble_dir="$(mktemp -d "$tmp/livingproof-assemble.XXXXXX")"',
    'livingproof report assemble --results-dir "$results_dir" --output "$assemble_dir"',
    'mkdir -p -- "$INPUT_OUTPUT"',
    'cp -R -- "$assemble_dir"/. "$INPUT_OUTPUT"/',
    ': > "$INPUT_OUTPUT/.nojekyll"',
    'chmod -R u=rwX,go=rX -- "$INPUT_OUTPUT"',
    ";;",
    "*)",
    "printf 'usage: run.sh pull|assemble\\n' >&2",
    "exit 2",
    ";;",
    "esac",
]

ALLOWED_RUNS = {
    'bash "${{ github.action_path }}/run.sh" pull',
    'bash "${{ github.action_path }}/run.sh" assemble',
}
_FLOORED = (
    "livingproof",
    "livingproof-results-github-actions",
    "livingproof-reporter",
)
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
    for name in ("INPUT_TARGET", "INPUT_WORKFLOW", "INPUT_PREFIX", "INPUT_OUTPUT", "GH_TOKEN"):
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


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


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
        "Pull saved runs",
        "Assemble the report",
        "Upload the report",
    ]
    pull_header, pull_body = steps[0]
    assemble_header, assemble_body = steps[1]
    _upload_header, upload_body = steps[2]
    assert pull_header.startswith("name:")
    assert assemble_header.startswith("name:")
    assert _step_run(pull_body) == 'bash "${{ github.action_path }}/run.sh" pull'
    assert _step_run(assemble_body) == 'bash "${{ github.action_path }}/run.sh" assemble'
    assert _step_run(upload_body) is None
    assert "GH_TOKEN: ${{ github.token }}" in pull_body
    assert "INPUT_TARGET: ${{ inputs.target }}" in pull_body
    assert "INPUT_WORKFLOW: ${{ inputs.workflow }}" in pull_body
    assert "INPUT_PREFIX: ${{ inputs.prefix }}" in pull_body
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
        'bash "${{ github.action_path }}/run.sh" pull',
        'bash "${{ github.action_path }}/run.sh" assemble',
    ]
    assert set(runs) == ALLOWED_RUNS
    assert _code_lines(RUN_SH) == RUN_SH_LINES


def test_action_never_calls_the_verifier():
    surfaces = [ACTION, RUN_SH, *_workflows()]
    hits = [str(path.relative_to(ROOT)) for path in surfaces if "verifier" in path.read_text()]
    assert hits == []


def test_action_and_workflows_do_not_report():
    surfaces = [ACTION, RUN_SH, *_workflows()]
    hits = []
    for path in surfaces:
        text = path.read_text(encoding="utf-8")
        # deploy-docs publishes the repository manual. Its pages: write permission
        # and stale-deploy step summary come from main, not from this action.
        if path == RELEASE_WORKFLOW:
            text = text.replace(_job(text, "deploy-docs"), "", 1)
        for pattern in REPORTING:
            if pattern.search(text):
                hits.append(f"{path.relative_to(ROOT)} matches {pattern.pattern}")
    assert hits == []
    exercise = _job(VERIFY_WORKFLOW.read_text(encoding="utf-8"), "exercise")
    assert "pull-requests: write" not in exercise
    assert "contents: read" in exercise
    assert "actions: read" in exercise
    assert "write" not in exercise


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


def test_assemble_always_targets_a_fresh_empty_directory(tmp_path):
    bin_dir, capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    publish = tmp_path / "publish"
    env["INPUT_OUTPUT"] = str(publish)
    results = tmp_path / "livingproof-report-results"
    results.mkdir()
    outputs: list[Path] = []
    publishes: list[Path] = []
    for index in range(2):
        publish = tmp_path / f"publish-{index}"
        env["INPUT_OUTPUT"] = str(publish)
        completed = _run("assemble", env, tmp_path)
        assert completed.returncode == 0, completed.stderr
        invocation = _invocations(capture)[-1]
        assert invocation[:4] == [
            "report",
            "assemble",
            "--results-dir",
            str(results),
        ]
        assert invocation[4] == "--output"
        output = Path(invocation[5])
        assert output != publish
        assert output.is_dir()
        assert list(output.iterdir()) == []
        assert output.name.startswith("livingproof-assemble.")
        assert not (output / ".nojekyll").exists()
        outputs.append(output)
        publishes.append(publish)
    assert outputs[0] != outputs[1]
    assert {(path / ".nojekyll").read_bytes() for path in publishes} == {b""}
    assert {path.resolve() for path in tmp_path.rglob(".nojekyll")} == {
        (path / ".nojekyll").resolve() for path in publishes
    }


def test_golden_assemble_twice_succeeds(tmp_path):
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
        assert _mode(publish) == 0o755
        assert _mode(publish / "runs") == 0o755
        assert _mode(publish / "index.json") == 0o644
        assert _mode(publish / "index.html") == 0o644
        assert _mode(publish / ".nojekyll") == 0o644
    assemble_dirs = sorted(tmp_path.glob("livingproof-assemble.*"))
    assert len(assemble_dirs) == 2
    for directory in assemble_dirs:
        assert directory.resolve() not in {path.resolve() for path in publishes}
        assert (directory / "index.html").is_file()
        assert (directory / "runs" / run_id / "run.json").is_file()
        assert not (directory / ".nojekyll").exists()
    assert {path.resolve() for path in tmp_path.rglob(".nojekyll")} == {
        (path / ".nojekyll").resolve() for path in publishes
    }


def test_assemble_refuses_a_non_empty_output(tmp_path):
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
    assert f"output {publish} exists and is not empty" in completed.stderr
    assert _tree_fingerprint(publish) == before
    assert (publish / "old.txt").read_text(encoding="utf-8") == "leave me\n"
    assert (stale / "run.json").read_text(encoding="utf-8") == '{"id": "stale"}\n'
    assert not (publish / "index.html").exists()
    assert not (publish / ".nojekyll").exists()
    assert list(tmp_path.glob("livingproof-assemble.*")) == []


def test_publish_files_are_readable_under_a_private_umask(tmp_path):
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
    assert _mode(publish) == 0o755
    assert _mode(publish / "runs") == 0o755
    assert _mode(publish / "index.json") == 0o644
    assert _mode(publish / ".nojekyll") == 0o644


def test_assemble_accepts_an_output_whose_name_starts_with_a_dash(tmp_path):
    bin_dir, _capture = _fake_livingproof(tmp_path)
    env = _base_env(tmp_path, bin_dir)
    env["INPUT_OUTPUT"] = "-site"
    (tmp_path / "livingproof-report-results").mkdir()
    completed = _run("assemble", env, tmp_path)
    assert completed.returncode == 0, completed.stderr
    publish = tmp_path / "-site"
    assert (publish / ".nojekyll").read_bytes() == b""
    assert _mode(publish) == 0o755
    assert _mode(publish / ".nojekyll") == 0o644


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
    assert "output" in text
    assert ".nojekyll" in text
    assert "RUNNER_TEMP" in text
    assert "mktemp -d" in text
    assert "pull-requests: write" in text
    assert "Living-Proof-Labs/report-action@<ref>" in text
    assert "uses: ./" not in text
    assert "exists and is not empty" in text
    assert "https://github.com/Living-Proof-Labs/livingproof-reporter/pull/23" in text
    assert "may allow" not in text
    assert "when uv is missing" not in text
    assert "whenever `Taskfile.yml` is present" in text
    assert "may allow" not in RUN_SH.read_text(encoding="utf-8")


def test_exercise_workflow_checks_the_golden_publish_directory():
    text = VERIFY_WORKFLOW.read_text(encoding="utf-8")
    exercise = _job(text, "exercise")
    assert "contents: read" in exercise
    assert "actions: read" in exercise
    assert "write" not in exercise
    assert "copy_golden" in exercise
    assert (
        "Living-Proof-Labs/livingproof-results-github-actions@"
        "67081d3709f2af20497cb9ff229d157d35d0d461 # v2.0.2"
    ) in exercise
    assert "uses: ./" in exercise
    assert "index.html" in exercise
    assert "index.json" in exercise
    assert "run.json" in exercise
    assert ".nojekyll" in exercise
    assert "GOLDEN_RUN_ID" in exercise
    assert "livingproof-assemble." in exercise
    assert "astral-sh/setup-uv@d4b2f3b6ecc6e67c4457f6d3e41ec42d3d0fcb86 # v5.4.2" in exercise
    assert "required-jobs: verify, exercise, release-candidate" in text
    assert "needs: [verify, exercise, release-candidate]" in text
    release = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    assert "actions: read" in _job(release, "verify")
