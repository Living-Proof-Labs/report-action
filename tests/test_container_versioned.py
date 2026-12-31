# SPDX-License-Identifier: Apache-2.0
"""Container mounts and ownership for versioned reports."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

DOCKER = '#!PYTHON\nimport json, os, subprocess, sys\nfrom pathlib import Path\n\nargs = sys.argv[1:]\nPath(os.environ["CAPTURE"]).write_text(json.dumps(args))\nmounts = {}\nenv = dict(os.environ)\ni = 0\nwhile i < len(args) - 1:\n    if args[i] == "-v":\n        fields = args[i + 1].split(":")\n        source, dest = fields[0], fields[1]\n        dest = os.path.normpath(dest)\n        if dest in mounts:\n            print("docker: Duplicate mount point: " + dest, file=sys.stderr)\n            sys.exit(125)\n        mounts[dest] = "ro" if len(fields) > 2 and fields[2] == "ro" else "rw"\n        i += 1\n    elif args[i] == "-e":\n        key, _, value = args[i + 1].partition("=")\n        env[key] = value\n        i += 1\n    i += 1\nif os.environ.get("EXECUTE_CONTAINER") != "1":\n    sys.exit(0)\n\ncommand = args[-1].replace("/action/run.sh", os.environ["ACTION_RUN"])\nsys.exit(subprocess.run(["bash", "-c", command], env=env).returncode)\n'
LIVING = '#!PYTHON\nimport os, subprocess, sys\nfrom pathlib import Path\n\nargs = sys.argv[1:]\nif args[:2] != ["report", "versioned"]:\n    sys.exit(0)\nfailure = os.environ.get("FAIL_REPORT") == "1"\noutput = Path(args[args.index("--output") + 1])\nif os.environ.get("FAIL_BEFORE_WRITE") == "1":\n    sys.exit(7)\noutput.mkdir(parents=True, exist_ok=True)\n(output / "index.html").write_text("reports")\n(output.parent / "404.html").write_text("<!-- livingproof-versioned-reports-404:begin -->")\nif "--rolling-viewer" in args:\n    rolling = Path(args[args.index("--rolling-viewer") + 1])\n    (rolling / "evidence-manifest.json").write_text("{}")\nsys.exit(7 if failure else 0)\n'
CHOWN = '#!PYTHON\nimport json, os, sys\nargs = sys.argv[1:]\nwith open(os.environ["CHOWN_LOG"], "a") as log:\n    log.write(json.dumps(args) + "\\n")\n'


def stub(path: Path, content: str) -> None:
    path.write_text(content.replace("#!PYTHON", f"#!{sys.executable}", 1), encoding="utf-8")
    path.chmod(0o755)


@pytest.fixture
def container(tmp_path):
    bins = tmp_path / "bin"
    bins.mkdir()
    runner = tmp_path / "runner"
    runner.mkdir()
    stub(bins / "docker", DOCKER)
    stub(bins / "livingproof", LIVING)
    stub(bins / "chown", CHOWN)
    capture = tmp_path / "capture.json"
    chown_log = tmp_path / "chown.jsonl"

    def run(inputs: dict[str, str], **extra: str):
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("INPUT_") and k not in ("GH_TOKEN", "GITHUB_TOKEN")
        }
        env.update(
            {
                "PATH": str(bins) + os.pathsep + env.get("PATH", ""),
                "RUNNER_TEMP": str(runner),
                "INPUT_IMAGE": "example/image",
                "CAPTURE": str(capture),
                "CHOWN_LOG": str(chown_log),
                "ACTION_RUN": str(ROOT / "run.sh"),
                "EXECUTE_CONTAINER": "1",
            }
        )
        env.update(inputs)
        env.update(extra)
        result = subprocess.run(
            ["bash", str(ROOT / "run.sh"), "container"],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        args = json.loads(capture.read_text()) if capture.exists() else []
        mounts = [args[i + 1] for i, arg in enumerate(args) if arg == "-v"]
        changes = (
            [json.loads(line) for line in chown_log.read_text().splitlines()]
            if chown_log.exists()
            else []
        )
        return result, mounts, changes

    return run


def inputs_for(kind: str, viewer: str, output: Path) -> dict[str, str]:
    if kind == "viewer":
        return {
            "INPUT_VIEWER_DIR": viewer,
            "INPUT_REPORT_VERSION": "1.0.0",
            "INPUT_OUTPUT": str(output),
        }
    return {
        "INPUT_VERSIONED_WORKFLOW": "owner/repo:qualify.yml",
        "INPUT_ROLLING_VIEWER": viewer,
        "INPUT_COMPRESS_EVIDENCE": "true",
        "INPUT_OUTPUT": str(output),
    }


@pytest.mark.parametrize("kind", ["viewer", "rolling"])
@pytest.mark.parametrize("suffix", ["", "/", "/."])
@pytest.mark.parametrize("in_temp", [False, True])
def test_parent_viewer_shares_one_writable_mount(tmp_path, container, kind, suffix, in_temp):
    site = tmp_path / "runner" if in_temp else tmp_path / "site"
    site.mkdir(exist_ok=True)
    output = site / "reports"
    result, mounts, _ = container(inputs_for(kind, str(site) + suffix, output))
    assert result.returncode == 0, result.stdout + result.stderr
    assert mounts.count(f"{site}:{site}") == 1
    assert not any(mount.endswith(":ro") for mount in mounts if mount != f"{ROOT}:/action:ro")
    assert (output / "index.html").is_file()


@pytest.mark.parametrize("kind", ["viewer", "rolling"])
def test_separate_viewer_keeps_its_mount_permissions(tmp_path, container, kind):
    site = tmp_path / "site"
    separate = tmp_path / "site-viewer"
    separate.mkdir()
    result, mounts, changes = container(inputs_for(kind, str(separate), site / "reports"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"{site}:{site}" in mounts
    expected = f"{separate}:{separate}" + (":ro" if kind == "viewer" else "")
    assert expected in mounts
    changed = [change[-1] for change in changes]
    if kind == "viewer":
        assert not any(
            path == str(separate) or path.startswith(str(separate) + "/") for path in changed
        )
    else:
        assert str(separate) in changed


def affected(changes: list[list[str]], path: Path) -> bool:
    owner = f"{os.getuid()}:{os.getgid()}"
    for change in changes:
        target = Path(change[-1])
        owner_arg = change[-2]
        if owner_arg != owner:
            continue
        if target == path:
            return True
        if "-hR" in change and path.is_relative_to(target):
            return True
    return False


@pytest.mark.parametrize("layout", ["separate", "parent", "temp"])
@pytest.mark.parametrize("fail", [False, True])
def test_container_restores_ownership_of_written_files(tmp_path, container, layout, fail):
    site = tmp_path / "runner" / "site" if layout == "temp" else tmp_path / "site"
    site.mkdir(parents=True)
    rolling = site if layout == "parent" else tmp_path / "rolling"
    rolling.mkdir(exist_ok=True)
    output = site / "reports"
    result, _, changes = container(
        inputs_for("rolling", str(rolling), output),
        FAIL_REPORT="1" if fail else "0",
    )
    assert result.returncode == (7 if fail else 0), result.stdout + result.stderr
    assert (rolling / "evidence-manifest.json").is_file()
    for path in [
        rolling,
        rolling / "evidence-manifest.json",
        output,
        output / "index.html",
        site / "404.html",
    ]:
        assert affected(changes, path), (path, changes)


def test_container_restores_shared_not_found_page_without_changing_viewer(tmp_path, container):
    site = tmp_path / "site"
    site.mkdir()
    original = site / "index.html"
    original.write_text("viewer")
    result, _, changes = container(inputs_for("viewer", str(site), site / "reports"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert affected(changes, site / "404.html")
    assert not affected(changes, original)
    assert not affected(changes, site)


def test_container_leaves_unrelated_not_found_page_unchanged_on_failure(tmp_path, container):
    site = tmp_path / "site"
    site.mkdir()
    (site / "404.html").write_text("manual not found")
    viewer = tmp_path / "viewer"
    viewer.mkdir()
    result, _, changes = container(
        inputs_for("viewer", str(viewer), site / "reports"), FAIL_BEFORE_WRITE="1"
    )
    assert result.returncode == 7
    assert not affected(changes, site / "404.html")
    assert not affected(changes, viewer)


def test_container_preserve_previous_restores_output_and_not_found_ownership(tmp_path, container):
    site = tmp_path / "site"
    site.mkdir()
    output = site / "reports"
    result, mounts, changes = container(
        {
            "INPUT_PRESERVE_PREVIOUS": "true",
            "INPUT_PREVIOUS_SITE": "https://example.com/project/",
            "INPUT_KEEP_VERSIONS": "5",
            "INPUT_PROTECT_VERSIONS": "1.0.0",
            "INPUT_OUTPUT": str(output),
        }
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"{site}:{site}" in mounts
    assert affected(changes, output / "index.html")
    assert affected(changes, site / "404.html")
