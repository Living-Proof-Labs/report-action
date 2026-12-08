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

The action calls `livingproof` on `PATH`. It does not install uv or these packages. Install them and put `livingproof` on `PATH`:

- `livingproof` (the `livingproof.commands` dispatcher; 4.0.0 or newer)
- `livingproof-results-github-actions` (`load` with `--workflow`, `--prefix`, and `--output`; 2.0.0 or newer)
- `livingproof-reporter` (`report assemble`; 3.2.0 or newer)

`>=` floors in `pyproject.toml` are those minimums. `uv.lock` is the only file that moves when a newer release is resolved.

This repository's verify workflow installs uv with the pinned `astral-sh/setup-uv` action whenever `Taskfile.yml` is present, then runs `task setup` and `task verify`.

## Usage

```yaml
permissions:
  contents: read
  actions: read
jobs:
  report:
    runs-on: ubuntu-24.04
    steps:
      - uses: Living-Proof-Labs/report-action@<ref>
        with:
          target: owner/repo#artifact_id
          workflow: ""
          prefix: ""
          output: report
```

`target` is `load`'s TARGET: `owner/repo#artifact_id`, or `owner/repo` when `workflow` is set. `workflow` and `prefix` are that command's optional flags. An empty value omits the flag. `output` is the publish folder. It must be missing or an empty directory. An output that exists and is not empty is refused, and that directory is left unchanged.

The uploaded artifact is named `livingproof-report-<run id>-<run attempt>`. Hidden files are included so `.nojekyll` is in the artifact.

## Fresh assemble folder and publish folder

Reporter 3.2.0 refuses an `--output` that is not empty and is not a conforming previous assemble. A folder that already holds an assemble plus `.nojekyll` is refused ([livingproof-reporter#17](https://github.com/Living-Proof-Labs/livingproof-reporter/pull/17)). [livingproof-reporter#23](https://github.com/Living-Proof-Labs/livingproof-reporter/pull/23) (issue 19) is Met and merged: assemble writes `.nojekyll` there. This action still copies into a separate publish folder. That copy will be dropped in a follow-up once a release that includes pull request 23 is out.

`run.sh` assembles into a new empty directory under `$RUNNER_TEMP` (`mktemp -d`). It copies that tree into `output` only when `output` is missing or empty, adds an empty `.nojekyll` there, and sets normal readable permissions. The upload step uploads that folder. Assemble is never pointed at the publish folder. An output that already has files is refused before assemble or copy, so stale files are not published.

## Relationships

Calls [Living Proof](https://github.com/Living-Proof-Labs/livingproof), uses the [Reporter](https://github.com/Living-Proof-Labs/livingproof-reporter) bundle, and reads through [GitHub Actions results](https://github.com/Living-Proof-Labs/livingproof-results-github-actions). [Verify Action](https://github.com/Living-Proof-Labs/verify-action) runs separately.
