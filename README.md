# report-action

## Scope

Publish the static viewer and refresh the index from already saved results. Run on demand or on a schedule; never rerun verification.

This repository is a thin skeleton. It pulls saved runs, assembles the static directory, and uploads that directory so it can be inspected.

What exists:

- **Pull.** `livingproof results-github-actions load`, from [livingproof-results-github-actions](https://github.com/Living-Proof-Labs/livingproof-results-github-actions). The action passes that command's own options through. It does not choose artifacts itself.
- **Assemble.** `livingproof report assemble`, from [livingproof-reporter](https://github.com/Living-Proof-Labs/livingproof-reporter). The action calls it. It does not write `index.json` or copy viewer files itself.
- **Upload.** The publish folder, as a workflow artifact (`actions/upload-artifact`).

What is planned, and not in this skeleton:

- Pages deploy
- A schedule

## Permissions

A job that runs this action needs `contents: read` and `actions: read`. `load` reads artifacts with the token in `GH_TOKEN`, which the action sets from `github.token`. The action does not request `pull-requests: write`, and it does not post comments, check runs, or step summaries.

`livingproof` must be on `PATH`. The verify workflow installs uv with the pinned `astral-sh/setup-uv` action when uv is missing, syncs this repo's lockfile, and prepends `.venv/bin`. Callers can do the same, or run in an environment that already has these packages installed:

- `livingproof` (the `livingproof.commands` dispatcher; 4.0.0 or newer)
- `livingproof-results-github-actions` (`load` with `--workflow`, `--prefix`, and `--output`; 2.0.0 or newer)
- `livingproof-reporter` (`report assemble`; 3.2.0 or newer)

`>=` floors in `pyproject.toml` are those minimums. `uv.lock` is the only file that moves when a newer release is resolved.

## Usage

```yaml
permissions:
  contents: read
  actions: read
jobs:
  report:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0
      - uses: astral-sh/setup-uv@d4b2f3b6ecc6e67c4457f6d3e41ec42d3d0fcb86 # v5.4.2
      - run: uv sync --locked --no-python-downloads
      - run: echo "$PWD/.venv/bin" >> "$GITHUB_PATH"
      - uses: ./
        with:
          target: owner/repo#artifact_id
          workflow: ""
          prefix: ""
          output: report
```

`target` is `load`'s TARGET: `owner/repo#artifact_id`, or `owner/repo` when `workflow` is set. `workflow` and `prefix` are that command's optional flags. An empty value omits the flag. `output` is the publish folder.

The uploaded artifact is named `livingproof-report-<run id>-<run attempt>`. Hidden files are included so `.nojekyll` is in the artifact.

## Fresh assemble folder and publish folder

Reporter 3.2.0 refuses an `--output` that is not empty and is not a conforming previous assemble. A folder that already holds an assemble plus `.nojekyll` is refused ([livingproof-reporter#17](https://github.com/Living-Proof-Labs/livingproof-reporter/pull/17)). [livingproof-reporter#19](https://github.com/Living-Proof-Labs/livingproof-reporter/issues/19) may allow `.nojekyll` later. This action does not depend on either behaviour.

`run.sh` always assembles into a new empty directory under `$RUNNER_TEMP` (`mktemp -d`). It then copies that tree into the separate publish folder (`output`) and adds an empty `.nojekyll` there. The upload step uploads the publish folder. Assemble is never pointed at the publish folder or at a caller's existing directory, so a second run still gets an empty assemble directory and does not trip the existing-output refusal.

## Relationships

Calls [Living Proof](https://github.com/Living-Proof-Labs/livingproof), uses the [Reporter](https://github.com/Living-Proof-Labs/livingproof-reporter) bundle, and reads through [GitHub Actions results](https://github.com/Living-Proof-Labs/livingproof-results-github-actions). [Verify Action](https://github.com/Living-Proof-Labs/verify-action) runs separately.
