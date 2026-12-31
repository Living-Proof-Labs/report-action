# report-action

## Scope

Publish the static viewer and refresh the index from already saved results. Run on demand or on a schedule; never rerun verification.

This repository is a thin skeleton. It pulls saved runs, assembles the static directory, and uploads that directory so it can be inspected.

What exists:

- **Pull.** `livingproof results-github-actions load`, from [livingproof-results-github-actions](https://github.com/Living-Proof-Labs/livingproof-results-github-actions). The action passes that command's own options through. It does not choose artifacts itself.
- **Assemble.** `livingproof report assemble`, from [livingproof-reporter](https://github.com/Living-Proof-Labs/livingproof-reporter). The action calls it. It does not write `index.json` or copy viewer files itself.
- **Upload.** The publish folder, as a workflow artifact (`actions/upload-artifact`).
- **Pages deploy, in the calling workflow.** The publish folder is a complete static site. Callers deploy it with the official `actions/upload-pages-artifact` and `actions/deploy-pages`, as [verification-report-template](https://github.com/Living-Proof-Labs/verification-report-template/blob/main/.github/workflows/verify-and-report.yml) does on each push to its default branch. See [Deploy to GitHub Pages](#deploy-to-github-pages).

What is planned, and not in this skeleton:

- A schedule
- History that outlives the retained results artifacts. Each report loads only the artifacts GitHub Actions still keeps, so an expired or deleted artifact drops its run from the next deploy.

## Permissions

A job that runs this action needs `contents: read` and `actions: read`. `load` reads artifacts with the token in `GH_TOKEN`, which the action sets from `github.token`. The action does not request `pull-requests: write`, and it does not post comments, check runs, or step summaries.

The action calls `livingproof` on `PATH`. It does not install uv or these packages. Install them and put `livingproof` on `PATH`:

- `livingproof` (the `livingproof.commands` dispatcher; 4.0.0 or newer)
- `livingproof-results-github-actions` (`load` with `--workflow`, `--prefix`, and `--output`; 2.0.0 or newer)
- `livingproof-reporter` (`report assemble`, which writes `.nojekyll`; 3.3.0 or newer)

Runs saved in the livingproof-results 4.0.0 layout (self-describing files, no `trials/<trial>/` folders) load with `livingproof-results-github-actions` 4.0.0 or newer and render with `livingproof-reporter` 5.0.0 or newer. Install versions that match the results your runs were saved with.

`>=` floors in `pyproject.toml` are those minimums. `uv.lock` is the only file that moves when a newer release is resolved.

This repository's verify workflow installs uv with the pinned `astral-sh/setup-uv` action whenever `Taskfile.yml` is present, then runs `task setup` and `task verify`.

## Usage

The action calls `livingproof` on `PATH`, or runs inside a Living Proof container image when `image` is set. When reporting on the current repository, `workflow` and `prefix` default automatically so a job needs only `target` and `output` (plus `image` when running without a prior setup step):

```yaml
permissions:
  contents: read
  actions: read
jobs:
  report:
    runs-on: ubuntu-24.04
    steps:
      - uses: astral-sh/setup-uv@d4b2f3b6ecc6e67c4457f6d3e41ec42d3d0fcb86 # v5.4.2
      - name: Install livingproof
        run: |
          uv tool install \
            --with 'livingproof-results-github-actions>=2.0.0' \
            --with 'livingproof-reporter>=3.3.0' \
            'livingproof>=4.0.0'
          echo "$HOME/.local/bin" >> "$GITHUB_PATH"
      - uses: Living-Proof-Labs/report-action@<ref>
        with:
          target: ${{ github.repository }}
          output: report
```

`target` is `load`'s TARGET: `owner/repo#artifact_id`, or `owner/repo` when loading workflow runs. Provide either `target` or `results-dir`, not both. `results-dir` must be an existing directory with no symlink components (and an absolute path when `image` is set); it assembles a local canonical results folder without downloading workflow artifacts. `workflow`, `prefix`, `limit`, and `include-workflow-dispatch` only apply with `target`, and `rebuild-index` only applies with `results-dir`. Set `rebuild-index: 'true'` to run `livingproof results index rebuild --store` on `results-dir` before assembly (`livingproof-results` 4.1.0 or newer).

`workflow` and `prefix` are optional. When `target` is the current repository (`${{ github.repository }}`) and `workflow` is empty, `workflow` defaults to the calling workflow's file; when `prefix` is empty alongside a resolved or explicit `workflow`, `prefix` defaults to `livingproof-results-` (the default artifact prefix of `livingproof-results-github-actions`). Explicit `workflow` and `prefix` values always win, and cross-repository or `owner/repo#artifact_id` targets leave empty values omitted so they behave unchanged. `limit` defaults to the loader default (`1`) when empty. Set `include-workflow-dispatch: 'true'` to pass `--include-workflow-dispatch` to `load` (requires `workflow`, either explicit or defaulted for the current repository, and `livingproof-results-github-actions` 4.7.0 or newer; cross-repo targets without `workflow` and `owner/repo#artifact_id` fail).

`image` and `image-version` optionally run `livingproof` inside a Living Proof container image (for example `ghcr.io/living-proof-labs/livingproof` with `image-version: 17.0.15`). `results-github-actions-version`, `reporter-version`, `results-version`, and `packages` install exact package versions with `livingproof install` before pulling runs and assembling the report when set; they default to `""` to keep the image's versions, so callers normally leave them unset. `packages` accepts space-separated `NAME=VERSION` specs (for example, an evaluator view package).

In container mode, when `viewer-dir` or `rolling-viewer` is the parent of `output`, the Action reuses the writable mount of that parent directory. Separate `viewer-dir` inputs remain read-only. After the run, files written to the output, the writable `rolling-viewer`, and the site-level `404.html` generated for versioned reports are returned to the caller's ownership.

`output` is the publish folder. Assemble writes that folder. It may be missing, an empty directory, a directory that holds only a regular `.nojekyll`, or a conforming previous assemble. An empty output string is refused before assemble. A file is refused, and a symlink is refused. Assemble refuses a directory that holds a stray file and leaves that directory unchanged.

Omit `artifact-name` or leave it empty to keep `livingproof-report-<run id>-<run attempt>`. For matrix jobs, give each report a unique name, for example `artifact-name: report-${{ matrix.case }}-${{ github.run_id }}-${{ github.run_attempt }}`. Hidden files are included so `.nojekyll` is in the artifact.

## Versioned reports

Set `report-version` to the publishing repository's version to publish its report
at `output/reports/<report-version>/`, with its own index. The rolling viewer
remains in `output/`. Set `previous-site` to the root URL of the previously
published site to carry earlier versions forward without rerunning anything.
These inputs require a livingproof-reporter release that provides
`livingproof report versioned`.

`keep-versions` is the single retention setting. The action passes it to
`livingproof report versioned --keep`. When empty, that command keeps the newest
**10** versions. Each publication prunes older versions.

```yaml
- uses: Living-Proof-Labs/report-action@<ref>
  with:
    target: MyOwner/my-repo
    report-version: '1.2.3'
    previous-site: https://example.com/project/
    keep-versions: '10'
    output: report
```

Use `viewer-dir` and `report-version` to publish an already assembled viewer.
Alternatively, use `versioned-workflow: owner/repo:qualify.yml` to publish every
saved result of completed default-branch workflow runs under their recorded
versions; `rolling-viewer` optionally supplies an existing rolling viewer.
Set `preserve-previous: 'true'` with `previous-site` (and omit `target`,
`results-dir`, `viewer-dir`, `versioned-workflow`, `rolling-viewer`,
`report-version`, `workflow`, `prefix`, `limit`, `rebuild-index`,
`include-workflow-dispatch`, `compress-evidence`, and `compress-trial-data`)
to carry earlier published versions forward without adding a new version, for
example during a pull request manual preview deploy. This requires a
`livingproof-reporter` release that provides `--preserve-previous` (pass
`reporter-version` when running on an older image). Pass the site's
`keep-versions`, `protect-versions`, and `max-site-size-mb` values so retention
and protection metadata stay consistent.
In these three modes, `output` is the versioned reports directory itself, such as
`artifacts/manual/html/reports` (use an absolute path when `image` is set).

Use `protect-versions` to list versions that must never be pruned, separated
by newlines or commas. The action passes each one as a repeated `--protect`.
Protected versions do not count toward `keep-versions`. Pass the complete list
on every publication.

`max-site-size-mb` is passed to `--max-site-size-mb`. When empty, the reporter
uses its default of **950** MB. If the assembled site exceeds this limit, the
reporter always keeps protected versions and the newest version, then adds
newer unprotected versions while they fit. Older unprotected versions that do
not fit are pruned and listed in the log and the workflow summary. If the
protected versions and the newest version alone exceed the limit, the action
fails and the calling workflow must not deploy. The limit is never raised
automatically. Earlier versions are carried forward from the
previously published site; GitHub workflow artifacts expire and are not a
permanent way to recover them.

Versioned publications also generate a site-level `404.html` through the reporter. A link to a pruned version returns HTTP 404 and shows that the versioned report is no longer published, with a link to the published version list.

Set `compress-evidence: 'true'` to compress large JSON evidence for the browser.

Set `compress-trial-data: 'true'` (default `false`) to enable compression and
also gzip trial-data JSON larger than 1,000,000 bytes. This applies to the new
version and to the rolling viewer in the same way as `compress-evidence`.
`run.json`, results, summaries, and directly linked files stay uncompressed.
The viewer's `evidence-manifest.json` maps each compressed file to its stored
URL-relative path, encoding, content type, and the SHA-256 and size of both
stored and decoded bytes. The default leaves trial data uncompressed.

Set `upload-artifact: 'false'` when the calling workflow deploys the output
itself and does not need a separate artifact.

## Deploy to GitHub Pages

This action stops at the uploaded publish folder. To put that folder on GitHub Pages, package it in the same job and deploy it from a separate job. Only the deploy job gets `pages: write` and `id-token: write`; the report job keeps `contents: read` and `actions: read`. This is the setup [verification-report-template](https://github.com/Living-Proof-Labs/verification-report-template/blob/main/.github/workflows/verify-and-report.yml) runs live:

```yaml
on:
  push:
    branches: [main]
  workflow_dispatch:
permissions:
  contents: read
  actions: read
jobs:
  report:
    runs-on: ubuntu-24.04
    outputs:
      pages-artifact-id: ${{ steps.pages.outputs.artifact_id }}
    steps:
      # ... save this run's results first ...
      - uses: Living-Proof-Labs/report-action@<ref>
        with:
          target: ${{ github.repository }}
          limit: '20'
          output: ${{ runner.temp }}/livingproof-report
          image: ghcr.io/living-proof-labs/livingproof:<version>
      - id: pages
        uses: actions/upload-pages-artifact@<full sha> # vX.Y.Z
        with:
          path: ${{ runner.temp }}/livingproof-report
          include-hidden-files: true
  deploy:
    needs: report
    runs-on: ubuntu-24.04
    concurrency:
      group: github-pages
      cancel-in-progress: false
    permissions:
      pages: write
      id-token: write
    environment:
      name: github-pages
      url: ${{ steps.deploy.outputs.page_url }}
    steps:
      - id: deploy
        uses: actions/deploy-pages@<full sha> # vX.Y.Z
```

History comes from `limit`: `load` reads up to that many recent default-branch runs (pull request runs are left out by default), and the published `index.json` records the limit and whether more runs were available. History lasts only as long as the results artifacts are kept (`retention-days` on the save step, or the repository default).

## Assemble

`run.sh` runs `livingproof report assemble` with `--output` set to the publish folder. Pull stores the results folder under `$RUNNER_TEMP`. [livingproof-reporter 3.3.0](https://github.com/Living-Proof-Labs/livingproof-reporter/releases/tag/v3.3.0) writes the viewer, the saved runs, and an empty `.nojekyll` ([livingproof-reporter#23](https://github.com/Living-Proof-Labs/livingproof-reporter/pull/23)). Assemble refuses a publish folder that holds a stray file and leaves those bytes unchanged, so the artifact does not pick up stale files.

## Relationships

Calls [Living Proof](https://github.com/Living-Proof-Labs/livingproof), uses the [Reporter](https://github.com/Living-Proof-Labs/livingproof-reporter) bundle, and reads through [GitHub Actions results](https://github.com/Living-Proof-Labs/livingproof-results-github-actions). [Verify Action](https://github.com/Living-Proof-Labs/verify-action) runs separately.
