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
| `categories/` | The category package: one directory per category (definition `<id>.json`, tree icon, description page, configuration page; optional `Light/` with variants of the icons for the Light theme), info file `categories.json` |
| `schema/index.schema.json` | JSON schema of the index |
| `schema/package.schema.json` | JSON schema of the package manifest of package schema 1 (`package.json`) |
| `schema/package2.schema.json` | JSON schema of the info file of package schema 2 (`<model id>.json`) |
| `schema/categories.schema.json`, `schema/category.schema.json` | JSON schemas of the category package (`categories/categories.json`) and of the category definitions (`categories/<id>/<id>.json`) |
| `tools/index_tool.py` | `check-package`, `build-package`, `add-version` and `validate` commands (Python 3, standard library; `jsonschema` optional) |
| `.github/workflows/validate-index.yml` | Validates pull requests (index and category package); packages added by a pull request are downloaded and verified |
| `.github/workflows/package-release.yml` | Reusable release workflow called by the component repositories |
| `.github/workflows/release-categories.yml` | Releases the category package (tags `categories-<version>`) |

## Releasing a component version

1. Update `version` in the info file (`<model id>.json`, package schema 1: `package.json`) of the component repository and commit.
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

## Changing the categories

The categories are defined once, in `categories/`. PowerSmart ships the current category package and installs a newer
version listed by the index automatically.

1. Edit the files of the category (or add a directory for a new category and list it in `categories/categories.json`,
   whose order is the order of the component tree), raise `version` in `categories/categories.json` and commit.
2. Push the tag `categories-<version>` (e.g. `git tag categories-1.1.0`). The release workflow validates the package,
   creates the release and opens the pull request which adds the version to `category-set` and updates `categories`.
3. Review and merge the pull request.

## Rules

- Published versions are immutable. Fix a broken release with a new version; withdraw it with `"yanked": true`.
- Model ids and category ids: lowercase letters, digits and `_`.
- A model belongs to a category of the category package; `add-version` refuses models of categories which are not
  declared. A model package carries only the description of its model (`ui`).
- The package ZIP of a model contains its info file, the library directory (without `repository-ignore` entries), the
  templates of `config-files` and `task-list` and the `ui` directory; `check-package` checks that the templates exist.

## Moving the index

Publish the index at the new location, then set `"redirect": "<new URL>"` in this file. PowerSmart follows the
redirect and stores the new location in its settings.
