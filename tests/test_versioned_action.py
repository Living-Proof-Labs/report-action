# SPDX-License-Identifier: Apache-2.0
"""Functional tests for publishing versioned reports through the report action."""

from __future__ import annotations

import functools
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from hashlib import sha256
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import livingproof_reporter
import livingproof_results
import pytest
import yaml
from livingproof_reporter.cli import report

ROOT = Path(__file__).resolve().parents[1]
ACTION = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


@pytest.fixture
def published(tmp_path):
    root = tmp_path / "published"
    root.mkdir()
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(root)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield root, f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()
    server.server_close()
    thread.join()


def requires_versioned():
    if "versioned" not in report.commands:
        pytest.skip("requires a livingproof-reporter release with report versioned")


class Action:
    def __init__(self, root: Path):
        self.root = root
        self.bin = root / "bin"
        self.bin.mkdir()
        package = str(Path(livingproof_reporter.__file__).resolve().parent.parent)
        launcher = self.bin / "livingproof"
        launcher.write_text(
            f"#!{sys.executable}\n"
            "import sys\n"
            f"sys.path.insert(0, {package!r})\n"
            "from livingproof_reporter.cli import report\n"
            "assert sys.argv[1] == 'report'\n"
            "report(args=sys.argv[2:], prog_name='livingproof report')\n",
            encoding="utf-8",
        )
        launcher.chmod(0o755)

    def run(self, mode: str, inputs: dict[str, str]):
        values = {name: spec.get("default", "") for name, spec in ACTION["inputs"].items()}
        values.update(inputs)
        step = next(step for step in ACTION["runs"]["steps"] if step.get("id") == mode)
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("INPUT_") and key not in ("GH_TOKEN", "GITHUB_TOKEN")
        }
        env["PATH"] = str(self.bin) + os.pathsep + env.get("PATH", "")
        env["RUNNER_TEMP"] = str(self.root)
        for key, expression in step["env"].items():
            expression = str(expression)
            match = re.fullmatch(r"\$\{\{ inputs\.([a-z0-9-]+) \}\}", expression)
            if match:
                env[key] = str(values[match.group(1)])
            else:
                env[key] = "" if "{{" in expression else expression
        return subprocess.run(
            ["bash", str(ROOT / "run.sh"), mode],
            env=env,
            cwd=self.root,
            text=True,
            capture_output=True,
            check=False,
        )

    def publish(self, inputs: dict[str, str], published: Path):
        for mode in ("pull", "assemble"):
            result = self.run(mode, inputs)
            assert result.returncode == 0, result.stdout + result.stderr
        return Path(inputs["output"])


def files(root: Path, exclude: str | None = None):
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and not (exclude and p.relative_to(root).as_posix().startswith(exclude))
    }


def versions(reports: Path):
    return set(json.loads((reports / "index.json").read_text())["versions"])


def deploy(source: Path, published: Path):
    for child in published.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()
    shutil.copytree(source, published, dirs_exist_ok=True)


def test_version_inputs_reach_every_execution_mode():
    steps = {step["id"]: step for step in ACTION["runs"]["steps"]}
    for mode in ("container", "pull", "assemble"):
        for name in (
            "report-version",
            "keep-versions",
            "previous-site",
            "preserve-previous",
            "viewer-dir",
            "versioned-workflow",
            "rolling-viewer",
            "compress-evidence",
            "compress-trial-data",
            "protect-versions",
            "max-site-size-mb",
        ):
            key = "INPUT_" + name.upper().replace("-", "_")
            assert steps[mode]["env"][key] == "$" + "{{ inputs." + name + " }}"
    assert ACTION["inputs"]["report-version"]["default"] == ""
    assert ACTION["inputs"]["upload-artifact"]["default"] == "true"
    assert steps["upload"]["if"] == "inputs.upload-artifact != 'false'"


@pytest.mark.parametrize("external", [False, True])
def test_action_publishes_versions_and_carries_them_forward(tmp_path, published, external):
    requires_versioned()
    web, url = published
    action = Action(tmp_path)
    results = Path(livingproof_results.copy_golden(tmp_path / "results"))

    previous_versions = {}
    sequence = [("1.0.0", None), ("1.1.0", None), ("1.2.0", "2")]
    for number, (version, keep) in enumerate(sequence):
        site = tmp_path / f"site-{number}"
        inputs = {
            "report-version": version,
            "previous-site": url,
            "upload-artifact": "false",
        }
        if keep is not None:
            inputs["keep-versions"] = keep
        if external:
            viewer = tmp_path / f"viewer-{number}"
            from livingproof_reporter.assemble import assemble

            assemble(results, viewer)
            before = files(viewer)
            site.mkdir()
            inputs.update({"viewer-dir": str(viewer), "output": str(site / "reports")})
        else:
            inputs.update({"results-dir": str(results), "output": str(site)})
        action.publish(inputs, web)
        reports = site / "reports"
        assert (reports / version / "index.html").is_file()
        index = json.loads((reports / version / "index.json").read_text())
        assert [entry["id"] for entry in index["runs"]] == livingproof_results.run_ids(results)
        for earlier, content in previous_versions.items():
            if earlier != version and (number < 2 or earlier == "1.1.0"):
                assert files(reports / earlier) == content
        if number == 0:
            assert versions(reports) == {"1.0.0"}
        elif number == 1:
            assert versions(reports) == {"1.0.0", "1.1.0"}
            assert json.loads((reports / "index.json").read_text())["keep"] == 10
        else:
            assert versions(reports) == {"1.1.0", "1.2.0"}
        if external:
            assert files(viewer) == before
        else:
            assert (site / "index.html").is_file()
            assert "versioned-report-storage" not in (site / "index.html").read_text()
        previous_versions = {
            version_name: files(reports / version_name) for version_name in versions(reports)
        }
        deploy(site, web)


def test_action_compresses_evidence_and_rejects_invalid_combinations(tmp_path, published):
    requires_versioned()
    action = Action(tmp_path)
    results = Path(livingproof_results.copy_golden(tmp_path / "results"))
    site = tmp_path / "compressed"
    inputs = {
        "results-dir": str(results),
        "report-version": "1.0.0",
        "output": str(site),
        "compress-evidence": "true",
    }
    action.publish(inputs, published[0])
    assert (site / "reports/1.0.0/index.json").is_file()
    assert json.loads((site / "index.json").read_text())["runs"]

    for mode in ("pull", "container"):
        bad = action.run(
            mode,
            {
                "viewer-dir": str(site),
                "target": "owner/repo",
                "report-version": "1.0.0",
                "output": str(tmp_path / "bad"),
            },
        )
        assert bad.returncode != 0
        assert "not more than one" in bad.stderr


def test_workflow_mode_forwards_inputs_in_host_and_container(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    capture = tmp_path / "capture.jsonl"
    for name in ("livingproof", "docker"):
        executable = bin_dir / name
        executable.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            f"with open({str(capture)!r}, 'a') as output:\n"
            f"    output.write(json.dumps([{name!r}, *sys.argv[1:]]) + '\\n')\n",
            encoding="utf-8",
        )
        executable.chmod(0o755)
    rolling = tmp_path / "site" / "docs" / "reports"
    rolling.mkdir(parents=True)
    action = Action.__new__(Action)
    action.root = tmp_path
    action.bin = bin_dir
    inputs = {
        "versioned-workflow": "owner/repo:qualify.yml",
        "rolling-viewer": str(rolling),
        "compress-evidence": "true",
        "keep-versions": "3",
        "previous-site": "https://example.com/project/",
        "output": str(tmp_path / "site" / "reports"),
        "image": "example/image",
    }
    for mode in ("pull", "assemble", "container"):
        result = action.run(mode, inputs)
        assert result.returncode == 0, result.stdout + result.stderr
    calls = [json.loads(line) for line in capture.read_text().splitlines()]
    assert calls[0] == [
        "livingproof",
        "report",
        "versioned",
        "--github-repository",
        "owner/repo",
        "--github-workflow",
        "qualify.yml",
        "--output",
        inputs["output"],
        "--rolling-viewer",
        str(rolling),
        "--keep",
        "3",
        "--previous-site",
        "https://example.com/project/",
        "--compress",
    ]
    container = calls[1]
    assert container[0] == "docker"
    assert "INPUT_VERSIONED_WORKFLOW=owner/repo:qualify.yml" in container
    assert f"INPUT_ROLLING_VIEWER={rolling}" in container
    assert "INPUT_COMPRESS_EVIDENCE=true" in container
    assert "INPUT_KEEP_VERSIONS=3" in container
    assert f"{rolling}:{rolling}" in container
    assert len(calls) == 2


def test_action_without_version_keeps_existing_layout(tmp_path, published):
    action = Action(tmp_path)
    results = Path(livingproof_results.copy_golden(tmp_path / "results"))
    site = tmp_path / "plain"
    action.publish({"results-dir": str(results), "output": str(site)}, published[0])
    assert (site / "index.html").is_file()
    assert not (site / "reports").exists()


@pytest.mark.parametrize(
    "protected",
    [
        "1.0.0, 1.1.0",
        "1.0.0\n1.1.0",
        " 1.0.0\r\n\n,1.1.0, ",
    ],
)
def test_action_protects_versions_and_enforces_size_limit(tmp_path, published, protected):
    requires_versioned()
    web, url = published
    action = Action(tmp_path)
    results = Path(livingproof_results.copy_golden(tmp_path / "results"))
    site = tmp_path / "unused"
    for number, version in enumerate(("1.0.0", "1.1.0", "1.2.0")):
        site = tmp_path / f"site-{number}"
        action.publish(
            {
                "results-dir": str(results),
                "report-version": version,
                "previous-site": url,
                "output": str(site),
                "keep-versions": "1",
                "protect-versions": protected,
            },
            web,
        )
        deploy(site, web)
    assert versions(site / "reports") == {"1.0.0", "1.1.0", "1.2.0"}

    previous = files(web)
    failed = tmp_path / "failed"
    from livingproof_reporter.assemble import assemble

    viewer = tmp_path / "viewer"
    assemble(results, viewer)
    result = action.run(
        "assemble",
        {
            "viewer-dir": str(viewer),
            "report-version": "1.3.0",
            "previous-site": url,
            "output": str(failed),
            "protect-versions": protected,
            "max-site-size-mb": "0.001",
        },
    )
    assert result.returncode != 0
    assert "limit of 0.001 MB" in result.stderr
    assert not failed.exists()
    assert files(web) == previous


def test_container_forwards_protection_and_size_limit(tmp_path):
    action = Action(tmp_path)
    capture = tmp_path / "docker.json"
    docker = action.bin / "docker"
    docker.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"open({str(capture)!r}, 'w').write(json.dumps(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    result = action.run(
        "container",
        {
            "versioned-workflow": "owner/repo:qualify.yml",
            "output": str(tmp_path / "site" / "reports"),
            "image": "example/image",
            "protect-versions": "1.0.0,1.1.0",
            "max-site-size-mb": "900",
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
    calls = json.loads(capture.read_text())
    assert "INPUT_PROTECT_VERSIONS=1.0.0,1.1.0" in calls
    assert "INPUT_MAX_SITE_SIZE_MB=900" in calls


@pytest.mark.parametrize("enabled", [None, "false", "true"])
def test_action_trial_data_compression_is_opt_in(tmp_path, published, enabled):
    requires_versioned()
    if enabled == "true" and "--compress-trial-data" not in {
        option for parameter in report.commands["versioned"].params for option in parameter.opts
    }:
        pytest.skip("requires a livingproof-reporter release with --compress-trial-data")
    results = Path(livingproof_results.copy_golden(tmp_path / "results"))
    run_id = livingproof_results.run_ids(results)[0]
    run = results / "runs" / run_id
    name = "evidence-manifest/trials/example/trial.json"
    relative = f"runs/{run_id}/{name}"
    data = json.dumps({"observations": "a" * 1_000_100}).encode()
    (results / relative).parent.mkdir(parents=True, exist_ok=True)
    (results / relative).write_bytes(data)
    manifest_path = run / "run.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["artifacts"].append(
        {
            "path": name,
            "sha256": sha256(data).hexdigest(),
            "media_type": "application/json",
            "size_bytes": len(data),
            "title": "Trial data",
            "description": "Recorded trial data.",
            "role": "file",
            "producer": "verifier",
        }
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    livingproof_results.rebuild_index(results)

    site = tmp_path / "site"
    inputs = {
        "results-dir": str(results),
        "report-version": "1.0.0",
        "output": str(site),
    }
    if enabled is None:
        inputs["compress-evidence"] = "true"
    else:
        inputs["compress-trial-data"] = enabled
    action = Action(tmp_path)
    action.publish(inputs, published[0])
    assert ACTION["inputs"]["compress-trial-data"]["default"] == "false"
    for viewer in (site / "reports/1.0.0", site):
        if enabled == "true":
            assert not (viewer / relative).exists()
            entry = json.loads((viewer / "evidence-manifest.json").read_text())["files"][relative]
            assert entry["path"] == relative
            stored = (viewer / entry["stored"]).read_bytes()
            assert sha256(stored).hexdigest() == entry["stored_sha256"]
            decoded = gzip.decompress(stored)
            assert decoded == data
            assert sha256(decoded).hexdigest() == entry["sha256"]
        else:
            assert (viewer / relative).read_bytes() == data
            assert not (viewer / (relative + ".report-gz")).exists()

    bad = action.run(
        "pull",
        {**inputs, "output": str(tmp_path / "bad"), "compress-trial-data": "yes"},
    )
    assert bad.returncode != 0
    assert "compress-trial-data must be true or false" in bad.stderr


def test_preserve_previous_forwards_inputs_and_rejects_conflicts(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    capture = tmp_path / "capture.jsonl"
    for name in ("livingproof", "docker"):
        executable = bin_dir / name
        executable.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            f"with open({str(capture)!r}, 'a') as output:\n"
            f"    output.write(json.dumps([{name!r}, *sys.argv[1:]]) + '\\n')\n",
            encoding="utf-8",
        )
        executable.chmod(0o755)
    action = Action.__new__(Action)
    action.root = tmp_path
    action.bin = bin_dir
    inputs = {
        "preserve-previous": "true",
        "previous-site": "https://example.com/project/",
        "keep-versions": "5",
        "protect-versions": "1.0.0, 1.1.0",
        "max-site-size-mb": "900",
        "output": str(tmp_path / "site" / "reports"),
        "image": "example/image",
    }
    for mode in ("pull", "assemble", "container"):
        result = action.run(mode, inputs)
        assert result.returncode == 0, result.stdout + result.stderr
    calls = [json.loads(line) for line in capture.read_text().splitlines()]
    assert calls[0] == [
        "livingproof",
        "report",
        "versioned",
        "--preserve-previous",
        "--output",
        inputs["output"],
        "--keep",
        "5",
        "--previous-site",
        "https://example.com/project/",
        "--protect",
        "1.0.0",
        "--protect",
        "1.1.0",
        "--max-site-size-mb",
        "900",
    ]
    assert "INPUT_PRESERVE_PREVIOUS=true" in calls[1]
    assert len(calls) == 2

    bad_bool = action.run("pull", {**inputs, "preserve-previous": "yes"})
    assert bad_bool.returncode != 0
    assert "preserve-previous must be true or false" in bad_bool.stderr

    missing_site = action.run("pull", {**inputs, "previous-site": ""})
    assert missing_site.returncode != 0
    assert "preserve-previous requires previous-site" in missing_site.stderr

    for conflict in (
        {"target": "owner/repo"},
        {"results-dir": str(tmp_path)},
        {"viewer-dir": str(tmp_path)},
        {"versioned-workflow": "owner/repo:verify.yml"},
        {"rolling-viewer": str(tmp_path)},
        {"report-version": "1.0.0"},
        {"workflow": "verify.yml"},
        {"prefix": "p-"},
        {"limit": "1"},
        {"rebuild-index": "true"},
        {"include-workflow-dispatch": "true"},
        {"compress-evidence": "true"},
        {"compress-trial-data": "true"},
    ):
        bad = action.run("pull", {**inputs, **conflict})
        assert bad.returncode != 0, conflict
        assert "cannot be combined" in bad.stderr


def test_preserve_previous_end_to_end(tmp_path, published):
    requires_versioned()
    if "--preserve-previous" not in {
        option for parameter in report.commands["versioned"].params for option in parameter.opts
    }:
        pytest.skip("requires a livingproof-reporter release with --preserve-previous")
    web, url = published
    action = Action(tmp_path)
    results = Path(livingproof_results.copy_golden(tmp_path / "results"))
    site0 = tmp_path / "site-0"
    action.publish(
        {"results-dir": str(results), "report-version": "1.0.0", "output": str(site0)},
        web,
    )
    deploy(site0, web)
    preview_site = tmp_path / "preview"
    preview_site.mkdir()
    action.publish(
        {
            "preserve-previous": "true",
            "previous-site": url,
            "output": str(preview_site / "reports"),
            "upload-artifact": "false",
        },
        web,
    )
    assert files(preview_site / "reports/1.0.0") == files(site0 / "reports/1.0.0")
    assert (preview_site / "404.html").is_file()


def test_viewer_dir_mode_compresses_rolling_viewer(tmp_path, published):
    requires_versioned()
    from livingproof_reporter.assemble import assemble

    web, url = published
    action = Action(tmp_path)
    results = Path(livingproof_results.copy_golden(tmp_path / "results"))
    site = tmp_path / "site"
    rolling = site / "docs" / "reports"
    assemble(results, rolling)
    run_dir = next((rolling / "runs").iterdir())
    large_json = run_dir / "large-evidence.json"
    large_json.write_text(json.dumps({"values": ["observation"] * 100000}), encoding="utf-8")
    rolling_index_before = (rolling / "index.json").read_bytes()

    viewer = tmp_path / "preview-viewer"
    assemble(results, viewer)

    inputs = {
        "viewer-dir": str(viewer),
        "report-version": "1.0.0",
        "rolling-viewer": str(rolling),
        "compress-trial-data": "true",
        "previous-site": url,
        "output": str(site / "reports"),
        "upload-artifact": "false",
    }
    action.publish(inputs, web)
    assert (site / "reports/1.0.0/index.json").is_file()
    assert (rolling / "evidence-manifest.json").is_file()
    assert not large_json.exists()
    assert large_json.with_name(large_json.name + ".report-gz").is_file()
    assert (rolling / "index.json").read_bytes() == rolling_index_before

    bad_no_compress = action.run(
        "pull",
        {
            "viewer-dir": str(viewer),
            "report-version": "1.0.0",
            "rolling-viewer": str(rolling),
            "output": str(site / "reports"),
        },
    )
    assert bad_no_compress.returncode != 0
    assert "requires compress-evidence or compress-trial-data" in bad_no_compress.stderr

    bad_mode = action.run(
        "pull",
        {
            "results-dir": str(results),
            "report-version": "1.0.0",
            "rolling-viewer": str(rolling),
            "compress-evidence": "true",
            "output": str(site),
        },
    )
    assert bad_mode.returncode != 0
    assert "requires versioned-workflow or viewer-dir" in bad_mode.stderr


def test_viewer_dir_rolling_viewer_forwards_in_host_and_container(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    capture = tmp_path / "capture.jsonl"
    for name in ("livingproof", "docker"):
        executable = bin_dir / name
        executable.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            f"with open({str(capture)!r}, 'a') as output:\n"
            f"    output.write(json.dumps([{name!r}, *sys.argv[1:]]) + '\\n')\n",
            encoding="utf-8",
        )
        executable.chmod(0o755)
    viewer = tmp_path / "viewer"
    viewer.mkdir()
    rolling = tmp_path / "site" / "docs" / "reports"
    rolling.mkdir(parents=True)
    action = Action.__new__(Action)
    action.root = tmp_path
    action.bin = bin_dir
    inputs = {
        "viewer-dir": str(viewer),
        "report-version": "1.0.0",
        "rolling-viewer": str(rolling),
        "compress-trial-data": "true",
        "output": str(tmp_path / "site" / "reports"),
        "image": "example/image",
    }
    for mode in ("pull", "assemble", "container"):
        result = action.run(mode, inputs)
        assert result.returncode == 0, result.stdout + result.stderr
    calls = [json.loads(line) for line in capture.read_text().splitlines()]
    assert calls[0] == [
        "livingproof",
        "report",
        "versioned",
        "--version",
        "1.0.0",
        "--viewer-dir",
        str(viewer),
        "--output",
        inputs["output"],
        "--compress-trial-data",
        "--compress",
        "--compress-rolling",
        str(rolling),
    ]
    container = calls[1]
    assert container[0] == "docker"
    assert f"INPUT_ROLLING_VIEWER={rolling}" in container
    assert f"{rolling}:{rolling}" in container
    assert len(calls) == 2
