#!/usr/bin/env python3
"""Maintenance tool of the PowerSmart component index.

Commands:
  check-package  Validates the package manifest (package.json) of a component repository against a release tag.
  add-version    Adds a released package ZIP to the index (creates the model entry if needed).
  validate       Validates the index (schema, ids, versions) and optionally downloads and verifies packages.

Only the Python standard library is required; 'jsonschema' is used for the schema check if installed.
"""

import argparse
import datetime
import hashlib
import json
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

SEMVER = re.compile(r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
ID = re.compile(r"^[a-z0-9_]+$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
SUPPORTED_PACKAGE_SCHEMA = 1
SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schema"


class ToolError(Exception):
    pass


# --------------------------------------------------------------------------------------------------------------------
# Helpers

def parse_semver(text):
    m = SEMVER.match(text or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4) or ""


def semver_key(text):
    """Sort key implementing SemVer precedence (pre-releases precede their release)."""
    major, minor, patch, pre = parse_semver(text)
    if not pre:
        return (major, minor, patch, 1, ())
    ids = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split("."))
    return (major, minor, patch, 0, ids)


def normalize_version(text):
    v = parse_semver(text)
    if v is None:
        raise ToolError(f"'{text}' is not a semantic version (MAJOR.MINOR.PATCH[-PRERELEASE])")
    return f"{v[0]}.{v[1]}.{v[2]}" + (f"-{v[3]}" if v[3] else "")


def load_json(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def write_json(path, data):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def schema_check(data, schema_file, label):
    try:
        import jsonschema  # type: ignore
    except ImportError:
        print(f"note: 'jsonschema' not installed, schema check of {label} skipped")
        return []
    schema = load_json(SCHEMA_DIR / schema_file)
    validator = jsonschema.Draft202012Validator(schema)
    return [f"{label}: {'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}" for e in validator.iter_errors(data)]


def check_manifest(manifest, label):
    errors = schema_check(manifest, "package.schema.json", label)
    if manifest.get("package-schema") != SUPPORTED_PACKAGE_SCHEMA:
        errors.append(f"{label}: package-schema must be {SUPPORTED_PACKAGE_SCHEMA}")
    if not ID.match(manifest.get("name", "")):
        errors.append(f"{label}: name must match {ID.pattern}")
    if not ID.match(manifest.get("category", "")):
        errors.append(f"{label}: category must match {ID.pattern}")
    if parse_semver(manifest.get("version", "")) is None:
        errors.append(f"{label}: version is not a semantic version")
    if "repository-ignore" in manifest:
        errors.append(f"{label}: 'repository-ignore' is not supported by packages; use 'export-ignore' in .gitattributes")
    return errors


# --------------------------------------------------------------------------------------------------------------------
# check-package

def cmd_check_package(args):
    manifest_file = Path(args.directory) / "package.json"
    if not manifest_file.is_file():
        raise ToolError(f"{manifest_file} not found")
    manifest = load_json(manifest_file)
    errors = check_manifest(manifest, "package.json")

    if args.tag:
        tag = args.tag
        if args.tag_prefix:
            if not tag.startswith(args.tag_prefix):
                errors.append(f"tag '{tag}' does not start with '{args.tag_prefix}'")
            tag = tag[len(args.tag_prefix):]
        if parse_semver(tag) is None:
            errors.append(f"tag '{args.tag}' must have the format {args.tag_prefix or ''}[v]MAJOR.MINOR.PATCH[-PRERELEASE]")
        try:
            if normalize_version(tag) != normalize_version(manifest.get("version", "")):
                errors.append(f"tag '{args.tag}' does not match the manifest version '{manifest.get('version')}'")
        except ToolError as e:
            errors.append(str(e))

    root = Path(args.directory) / manifest.get("root-directory", "")
    for entry in manifest.get("files", []):
        if not (root / entry.get("path", "")).is_file():
            errors.append(f"file '{entry.get('path')}' listed in package.json not found below '{manifest.get('root-directory')}'")
    for cfg in manifest.get("config-files", []):
        template = cfg.get("template", "")
        if template and not (Path(args.directory) / template).is_file():
            errors.append(f"config template '{template}' not found (paths are relative to the package root)")

    if errors:
        raise ToolError("\n".join(errors))
    print(f"package {manifest['name']} {manifest['version']} ({manifest['category']}): OK")
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as f:
            f.write(f"id={manifest['name']}\nversion={normalize_version(manifest['version'])}\ncategory={manifest['category']}\n")


# --------------------------------------------------------------------------------------------------------------------
# add-version

def cmd_add_version(args):
    index = load_json(args.index)
    zip_path = Path(args.zip)
    with zipfile.ZipFile(zip_path) as z:
        if "package.json" not in z.namelist():
            raise ToolError(f"{zip_path}: package.json not found at the root of the archive")
        manifest = json.loads(z.read("package.json").decode("utf-8-sig"))

    errors = check_manifest(manifest, f"{zip_path.name}:package.json")
    if errors:
        raise ToolError("\n".join(errors))

    model_id = manifest["name"]
    version = normalize_version(manifest["version"])
    category = manifest["category"]
    if not any(c["id"] == category for c in index["categories"]):
        raise ToolError(f"category '{category}' is not declared in the index")

    model = next((m for m in index["models"] if m["id"] == model_id), None)
    if model is None:
        model = {"id": model_id, "category": category, "label": "", "description": "", "family": "", "subfamilies": [], "versions": []}
        index["models"].append(model)
        print(f"model '{model_id}' added to category '{category}'")
    elif model["category"] != category:
        raise ToolError(f"model '{model_id}' belongs to category '{model['category']}', the package declares '{category}'")

    if any(normalize_version(v["version"]) == version for v in model["versions"]):
        raise ToolError(f"{model_id} {version} is listed already; published versions are immutable")

    entry = {
        "version": version,
        "released": args.released or datetime.date.today().isoformat(),
        "url": args.url,
        "sha256": sha256_of(zip_path),
        "size": zip_path.stat().st_size,
        "package-schema": manifest["package-schema"],
        "min-app-version": normalize_version(manifest["min-app-version"]),
    }
    if manifest.get("compiler-requirements"):
        entry["compiler-requirements"] = manifest["compiler-requirements"]
    if args.release_notes:
        entry["release-notes"] = args.release_notes
    entry["yanked"] = False

    model["versions"].append(entry)
    model["versions"].sort(key=lambda v: semver_key(v["version"]), reverse=True)

    # The model information follows the newest version
    if model["versions"][0] is entry:
        model["label"] = manifest.get("label", model["label"])
        model["description"] = manifest.get("description", model["description"])
        model["family"] = manifest.get("family", model["family"])
        model["subfamilies"] = manifest.get("subfamilies", model["subfamilies"])
        if args.homepage:
            model["homepage"] = args.homepage

    order = {c["id"]: i for i, c in enumerate(index["categories"])}
    index["models"].sort(key=lambda m: (order.get(m["category"], len(order)), m["id"]))
    index["generated"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_json(args.index, index)
    print(f"{model_id} {version} added (sha256 {entry['sha256']}, {entry['size']} bytes)")


# --------------------------------------------------------------------------------------------------------------------
# validate

def cmd_validate(args):
    index = load_json(args.index)
    errors = schema_check(index, "index.schema.json", "index")

    category_ids = [c.get("id") for c in index.get("categories", [])]
    for dup in {c for c in category_ids if category_ids.count(c) > 1}:
        errors.append(f"category '{dup}' declared more than once")

    model_ids = [m.get("id") for m in index.get("models", [])]
    for dup in {m for m in model_ids if model_ids.count(m) > 1}:
        errors.append(f"model '{dup}' declared more than once")

    base_urls = set()
    if args.base:
        try:
            base = load_json(args.base)
            base_urls = {v["url"] for m in base.get("models", []) for v in m.get("versions", [])}
        except FileNotFoundError:
            pass

    to_check = []
    for m in index.get("models", []):
        label = f"model '{m.get('id')}'"
        if m.get("category") not in category_ids:
            errors.append(f"{label}: unknown category '{m.get('category')}'")
        versions = m.get("versions", [])
        parsed = [v.get("version", "") for v in versions]
        if any(parse_semver(v) is None for v in parsed):
            errors.append(f"{label}: invalid version number(s)")
            continue
        normalized = [normalize_version(v) for v in parsed]
        for dup in {v for v in normalized if normalized.count(v) > 1}:
            errors.append(f"{label}: version {dup} listed more than once")
        if parsed != sorted(parsed, key=semver_key, reverse=True):
            errors.append(f"{label}: versions must be ordered newest first")
        for v in versions:
            if not SHA256.match(v.get("sha256", "")):
                errors.append(f"{label} {v.get('version')}: invalid sha256")
            if args.check_downloads == "all" or (args.check_downloads == "new" and v.get("url") not in base_urls):
                to_check.append((m.get("id"), v))

    for model_id, v in to_check:
        label = f"{model_id} {v['version']}"
        try:
            request = urllib.request.Request(v["url"], headers={"User-Agent": "powersmart-index-validator"})
            with urllib.request.urlopen(request, timeout=120) as response:
                data = response.read()
        except Exception as e:  # noqa: BLE001
            errors.append(f"{label}: download of '{v['url']}' failed: {e}")
            continue
        if len(data) != v["size"]:
            errors.append(f"{label}: size mismatch (index {v['size']}, download {len(data)})")
        digest = hashlib.sha256(data).hexdigest()
        if digest != v["sha256"]:
            errors.append(f"{label}: sha256 mismatch (index {v['sha256']}, download {digest})")
        else:
            print(f"{label}: download verified")

    if errors:
        raise ToolError("\n".join(errors))
    print(f"index OK: {len(category_ids)} categories, {len(model_ids)} models, "
          f"{sum(len(m.get('versions', [])) for m in index.get('models', []))} versions")


# --------------------------------------------------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("check-package", help="validate package.json of a component repository")
    p.add_argument("directory", help="package root (repository root)")
    p.add_argument("--tag", help="release tag to compare with the manifest version (e.g. v1.2.0)")
    p.add_argument("--tag-prefix", default="", help="prefix of the tag in shared repositories (e.g. 'p33a_rtos_r6g2/')")
    p.add_argument("--github-output", help="file to write the outputs id, version and category to ($GITHUB_OUTPUT)")
    p.set_defaults(func=cmd_check_package)

    p = sub.add_parser("add-version", help="add a released package to the index")
    p.add_argument("--index", default="components.index.json")
    p.add_argument("--zip", required=True, help="package ZIP file")
    p.add_argument("--url", required=True, help="download URL of the package ZIP file")
    p.add_argument("--released", help="release date (YYYY-MM-DD, default: today)")
    p.add_argument("--release-notes", help="URL of the release notes")
    p.add_argument("--homepage", help="URL of the repository or documentation")
    p.set_defaults(func=cmd_add_version)

    p = sub.add_parser("validate", help="validate the index")
    p.add_argument("--index", default="components.index.json")
    p.add_argument("--check-downloads", choices=["none", "new", "all"], default="none",
                   help="download and verify packages: 'new' = URLs not listed in --base")
    p.add_argument("--base", help="index of the base branch (for --check-downloads new)")
    p.set_defaults(func=cmd_validate)

    args = parser.parse_args()
    try:
        args.func(args)
    except ToolError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
