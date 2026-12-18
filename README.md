# PowerSmart Component Index

This repository publishes `components.index.json`, the list of the component packages PowerSmart Nexus can download.
PowerSmart reads it from

```
https://raw.githubusercontent.com/areiter128/powersmart-index/main/components.index.json
```

The index lists categories (e.g. `rtos`), models (e.g. `p33a_rtos_r6g2`) and the published versions of each model with
the download URL, SHA-256 checksum and size of the package ZIP file. The packages themselves are assets of the GitHub
releases of the component repositories. PowerSmart uses neither Git nor the GitHub API.

The formats are specified in *Component Packages Specification.md* of the PowerSmart Nexus repository.

## Contents

| Path | Purpose |
|---|---|
| `components.index.json` | The index |
| `schema/index.schema.json` | JSON schema of the index |
| `schema/package.schema.json` | JSON schema of the package manifest (`package.json`) |
| `tools/index_tool.py` | `check-package`, `add-version` and `validate` commands (Python 3, standard library; `jsonschema` optional) |
| `.github/workflows/validate-index.yml` | Validates pull requests; packages added by a pull request are downloaded and verified |
| `.github/workflows/package-release.yml` | Reusable release workflow called by the component repositories |

## Releasing a component version

1. Update `version` in `package.json` of the component repository and commit.
2. Push the tag matching `version` (with or without leading `v`): `git tag 1.2.0` and `git push origin 1.2.0`.
3. The release workflow of the component repository validates the manifest, builds the package ZIP, creates the
   GitHub release and opens a pull request here.
4. Review and merge the pull request. The version is now visible in PowerSmart.

Without the secret `INDEX_REPO_TOKEN` in the component repository, step 3 ends after creating the release; add the
version manually (the command is printed by the workflow):

```
python tools/index_tool.py add-version --zip p33a_rtos_r6g2-1.2.0.zip \
  --url https://github.com/<owner>/<repo>/releases/download/v1.2.0/p33a_rtos_r6g2-1.2.0.zip \
  --release-notes https://github.com/<owner>/<repo>/releases/tag/v1.2.0 \
  --homepage https://github.com/<owner>/<repo>
python tools/index_tool.py validate --check-downloads all
```

## Rules

- Published versions are immutable. Fix a broken release with a new version; withdraw it with `"yanked": true`.
- Model ids and category ids: lowercase letters, digits and `_`.
- A new category requires a pull request adding it to `categories`.

## Moving the index

Publish the index at the new location, then set `"redirect": "<new URL>"` in this file. PowerSmart follows the
redirect and stores the new location in its settings.
