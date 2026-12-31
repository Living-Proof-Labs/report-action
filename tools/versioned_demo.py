# SPDX-License-Identifier: Apache-2.0
"""Support the CI demonstration of successive versioned report publications."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def hashes(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def stop(work: Path) -> None:
    pid_file = work / "server.pid"
    if pid_file.exists():
        pid = int(pid_file.read_text())
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        pid_file.unlink()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["prepare", "serve", "stop", "finish"])
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--site", type=Path)
    args = parser.parse_args()
    work = args.work.resolve()

    if args.command == "prepare":
        import livingproof_results

        work.mkdir(parents=True, exist_ok=True)
        livingproof_results.copy_golden(work / "results")
    elif args.command == "serve":
        first = work / "first"
        assert (first / "reports/1.0.0/index.html").is_file()
        (work / "first-hashes.json").write_text(json.dumps(hashes(first / "reports/1.0.0")))
        shutil.copytree(
            first,
            work / "viewer",
            ignore=lambda directory, names: ["reports"] if Path(directory) == first else [],
        )

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with (work / "server.log").open("w") as log:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "http.server",
                    str(port),
                    "--bind",
                    "127.0.0.1",
                    "--directory",
                    str(first),
                ],
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        (work / "server.pid").write_text(str(process.pid))
        url = f"http://127.0.0.1:{port}/"
        for _ in range(100):
            try:
                with urllib.request.urlopen(url + "reports/index.json", timeout=1):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise SystemExit("The previous report site did not start.")
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write(f"url={url}\n")
    elif args.command == "stop":
        stop(work)
    else:
        site = args.site
        assert site is not None
        reports = site / "reports"
        catalog = json.loads((reports / "index.json").read_text())
        expected = {"1.0.0", "1.1.0"}
        assert set(catalog["versions"]) == expected, catalog
        for version in expected:
            assert (reports / version / "index.html").is_file()
            assert json.loads((reports / version / "index.json").read_text())["runs"]
        assert hashes(reports / "1.0.0") == json.loads((work / "first-hashes.json").read_text())
        index = (reports / "index.html").read_text()
        assert '<link rel="stylesheet" href="1.1.0/style.css">' in index
        for version in expected:
            assert ('href="' + version + '/index.html"') in index
        assert "This versioned report is no longer published" in (site / "404.html").read_text()

        container = work / "viewer"
        assert (container / "reports/1.1.0/index.html").is_file()
        uid, gid = os.getuid(), os.getgid()
        for path in [container, *container.rglob("*")]:
            st = path.lstat()
            assert (st.st_uid, st.st_gid) == (uid, gid), (
                f"{path} is owned by {st.st_uid}:{st.st_gid}, expected {uid}:{gid}"
            )
        commit = os.environ.get("DEMO_COMMIT", "")
        if commit:
            (reports / "build.json").write_text(
                json.dumps({"commit": commit, "versions": sorted(expected)}) + "\n"
            )


if __name__ == "__main__":
    main()
