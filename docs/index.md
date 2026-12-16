# Report Action

Publishes reports from stored verification results.

## Scope

Publish the static viewer and refresh the index from already saved results. Run on
demand or on a schedule; never rerun verification.

## Current limits

- This repository is a thin skeleton. It pulls saved runs, assembles the static
  directory, and uploads that directory as a workflow artifact.
- Pages deploy and a schedule are planned and not in this skeleton.
- The action calls `livingproof` on `PATH`; it does not install uv or the packages.

## First useful action

Copy the workflow example on [Inputs and outputs](../inputs.md) into a job with
`contents: read` and `actions: read`, and set `target` to a saved run artifact. The
permissions and folder rules are on [Contracts](../contracts.md).

- [Documentation home](https://docs.livingprooflabs.com/)
- [Repository overview](../README.md)
- [Fixture report gallery](gallery.md)
- [Contribute](contribute.md)
- [Help](../help.md)
