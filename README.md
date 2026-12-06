# report-action

## Scope

Publish the static viewer and refresh the index from already saved results. Run on demand or on a schedule; never rerun verification.

## Technology

Reusable GitHub Actions workflow (YAML) and the Living Proof image.

## Relationships

Calls [Living Proof](https://github.com/Living-Proof-Labs/livingproof), uses the [Reporter](https://github.com/Living-Proof-Labs/livingproof-reporter) bundle, and reads through the configured [Results](https://github.com/Living-Proof-Labs/livingproof-results) adapter.
