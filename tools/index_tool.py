#!/usr/bin/env python3
"""Maintenance tool of the PowerSmart component index.

Commands:
  check-package  Validates the package manifest of a component repository against a release tag.
  build-package  Builds the package ZIP of a component repository (package schema 2).
  add-version    Adds a released package ZIP to the index (creates the model entry if needed).
  validate       Validates the index (schema, ids, versions) and optionally downloads and verifies packages.

Package manifests:
  schema 1  'package.json' at the package root; ZIP built with 'git archive' (.gitattributes export-ignore)
  schema 2  '<model id>.json' (info file) at the package root, on top of the library directory; the ZIP contains the
            info file and the library directory without the 'repository-ignore' entries

Only the Python standard library is required; 'jsonschema' is used for the schema check if installed.
"""

import argparse
import datetime
import fnmatch
import hashlib
import json
import re
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

SEMVER = re.compile(r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
LOOSE_VERSION = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?$")
ID = re.compile(r"^[a-z0-9_]+$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
DEVICE_MACRO = re.compile(r"__((?:ds)?PIC\d\d[A-Z]{1,2}\d+[A-Z]+\d+[A-Z]*)__")
C_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)
SUPPORTED_PACKAGE_SCHEMAS = (1, 2)
SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schema"
ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)


class ToolError(Exception):
    pass


# --------------------------------------------------------------------------------------------------------------------
# Versions and version ranges

def parse_semver(text):
    m = SEMVER.match(text or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4) or ""


def parse_loose(text):
    """Parses '3', '3.30' or '3.30.1' (missing numbers are 0), e.g. toolchain versions."""
    m = LOOSE_VERSION.match((text or "").strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0), m.group(4) or ""


def semver_key(text):
    """Sort key implementing SemVer precedence (pre-releases precede their release)."""
    major, minor, patch, pre = parse_loose(text)
    if not pre:
        return (major, minor, patch, 1, ())
    ids = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split("."))
    return (major, minor, patch, 0, ids)


def normalize_version(text):
    v = parse_semver(text)
    if v is None:
        raise ToolError(f"'{text}' is not a semantic version (MAJOR.MINOR.PATCH[-PRERELEASE])")
    return f"{v[0]}.{v[1]}.{v[2]}" + (f"-{v[3]}" if v[3] else "")


COMPARATOR = re.compile(r"^(>=|<=|>|<|=|\^|~)?\s*(\S+)$")


def parse_range(text):
    """Parses a version range ('>=3.30', '>=2.0.0 <3.0.0', '^2.1.0', '~2.1.0', '2.1.0', alternatives with '||').
    Returns a list of alternatives, each a list of (operator, version key) comparators."""
    alternatives = []
    for alternative in (text or "").split("||"):
        tokens = re.findall(r"(?:>=|<=|>|<|=|\^|~)?\s*[^\s<>=^~|]+", alternative.strip())
        if not tokens:
            raise ToolError(f"empty version range '{text}'")
        comparators = []
        for token in tokens:
            m = COMPARATOR.match(token.strip())
            v = parse_loose(m.group(2)) if m else None
            if v is None:
                raise ToolError(f"invalid version range '{text}'")
            op = m.group(1) or "="
            major, minor, patch, pre = v
            if op == "^":
                upper = (major + 1, 0, 0) if major > 0 else ((0, minor + 1, 0) if minor > 0 else (0, 0, patch + 1))
                comparators += [(">=", semver_key(f"{major}.{minor}.{patch}{'-' + pre if pre else ''}")), ("<", semver_key("%d.%d.%d-0" % upper))]
            elif op == "~":
                comparators += [(">=", semver_key(f"{major}.{minor}.{patch}{'-' + pre if pre else ''}")), ("<", semver_key(f"{major}.{minor + 1}.0-0"))]
            else:
                comparators.append((op, semver_key(f"{major}.{minor}.{patch}{'-' + pre if pre else ''}")))
        alternatives.append(comparators)
    return alternatives


def range_minimum(text):
    """Lowest version allowed by a range (e.g. '>=2.0.0 <3.0.0' -> '2.0.0'), or None if unbounded."""
    lows = []
    for alternative in parse_range(text):
        bounds = [key for op, key in alternative if op in (">=", "=", ">")]
        if not bounds:
            return None
        lows.append(max(bounds))
    low = min(lows)
    return f"{low[0]}.{low[1]}.{low[2]}"


# --------------------------------------------------------------------------------------------------------------------
# Files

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


def read_manifest_from_directory(directory):
    root = Path(directory)
    if (root / "package.json").is_file():
        return root / "package.json", load_json(root / "package.json")
    candidates = []
    for f in sorted(root.glob("*.json")):
        try:
            data = load_json(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and "package-schema" in data:
            candidates.append((f, data))
    if len(candidates) != 1:
        raise ToolError(f"{root}: expected one package manifest ('package.json' or '<model id>.json' with 'package-schema'), found {len(candidates)}")
    return candidates[0]


def read_manifest_from_zip(zip_path):
    with zipfile.ZipFile(zip_path) as z:
        root_files = [n for n in z.namelist() if "/" not in n]
        if "package.json" in root_files:
            return "package.json", json.loads(z.read("package.json").decode("utf-8-sig"))
        candidates = []
        for name in root_files:
            if not name.endswith(".json"):
                continue
            try:
                data = json.loads(z.read(name).decode("utf-8-sig"))
            except ValueError:
                continue
            if isinstance(data, dict) and "package-schema" in data:
                candidates.append((name, data))
    if len(candidates) != 1:
        raise ToolError(f"{zip_path}: expected one package manifest at the root of the archive, found {len(candidates)}")
    return candidates[0]


def ignored(path, patterns):
    """True if a path (relative, '/') matches a 'repository-ignore' entry:
    'name/' a directory of this name at any level, 'a/b' (containing '/') a path (glob) from the root,
    'name' a file name (glob) at any level."""
    parts = PurePosixPath(path).parts
    for pattern in patterns:
        p = pattern.strip()
        if not p:
            continue
        if p.endswith("/") and "/" not in p[:-1]:
            if any(fnmatch.fnmatchcase(part, p[:-1]) for part in parts[:-1]):
                return True
        elif "/" in p.rstrip("/"):
            prefix = p.rstrip("/")
            if fnmatch.fnmatchcase(path, prefix) or fnmatch.fnmatchcase(path, prefix + "/*") or path.startswith(prefix + "/"):
                return True
        elif fnmatch.fnmatchcase(parts[-1], p):
            return True
    return False


def device_matches(device, patterns):
    return any(fnmatch.fnmatchcase(device.lower(), p.lower()) for p in patterns)


# --------------------------------------------------------------------------------------------------------------------
# Manifest checks

def check_manifest(manifest, label):
    schema = manifest.get("package-schema")
    if schema not in SUPPORTED_PACKAGE_SCHEMAS:
        return [f"{label}: package-schema must be one of {SUPPORTED_PACKAGE_SCHEMAS}"]
    data = {k: v for k, v in manifest.items() if k != "_file"}
    errors = schema_check(data, "package.schema.json" if schema == 1 else "package2.schema.json", label)
    if not ID.match(manifest.get("name", "")):
        errors.append(f"{label}: name must match {ID.pattern}")
    if not ID.match(manifest.get("category", "")):
        errors.append(f"{label}: category must match {ID.pattern}")
    if parse_semver(manifest.get("version", "")) is None:
        errors.append(f"{label}: version is not a semantic version")
    if schema == 1:
        if "repository-ignore" in manifest:
            errors.append(f"{label}: 'repository-ignore' is not supported by package schema 1; use 'export-ignore' in .gitattributes")
        return errors

    requirements = manifest.get("requirements", {})
    for key in ("app",):
        if key in requirements:
            try:
                parse_range(requirements[key])
            except ToolError as e:
                errors.append(f"{label}: requirements.{key}: {e}")
    toolchain = requirements.get("toolchain")
    if toolchain and "version" in toolchain:
        try:
            parse_range(toolchain["version"])
        except ToolError as e:
            errors.append(f"{label}: requirements.toolchain.version: {e}")
    for i, dep in enumerate(manifest.get("dependencies", [])):
        if ("category" in dep) == ("model" in dep):
            errors.append(f"{label}: dependencies[{i}] needs either 'category' or 'model'")
        if "version" in dep:
            try:
                parse_range(dep["version"])
            except ToolError as e:
                errors.append(f"{label}: dependencies[{i}].version: {e}")
    if manifest.get("name") and Path(manifest.get("_file", manifest["name"] + ".json")).name != manifest["name"] + ".json":
        errors.append(f"{label}: the info file must be named '{manifest['name']}.json'")
    return errors


def package_files(directory, manifest_file, manifest):
    """Files of a schema 2 package (tracked files of the repository): the info file and the library directory
    without the 'repository-ignore' entries. Paths relative to the package root, '/' separated, sorted."""
    root = Path(directory)
    result = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True)
    tracked = [f for f in result.stdout.decode("utf-8").split("\0") if f]
    library = manifest["library"]["directory"].strip("/")
    patterns = manifest.get("repository-ignore", [])
    files = [f for f in tracked if (f == library or f.startswith(library + "/")) and not ignored(f, patterns)]
    # Configuration file templates (relative to the package root) are part of the package, also outside the library
    for cfg in manifest.get("config-files", []):
        template = cfg.get("template", "").replace("\\", "/")
        if template and template in tracked and template not in files:
            files.append(template)
    return [Path(manifest_file).name] + sorted(files)


# --------------------------------------------------------------------------------------------------------------------
# check-package

def cmd_check_package(args):
    manifest_file, manifest = read_manifest_from_directory(args.directory)
    manifest = dict(manifest, _file=str(manifest_file))
    errors = check_manifest(manifest, manifest_file.name)
    schema = manifest.get("package-schema")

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

    root = Path(args.directory)
    if schema == 1:
        library_root = root / manifest.get("root-directory", "")
        for entry in manifest.get("files", []):
            if not (library_root / entry.get("path", "")).is_file():
                errors.append(f"file '{entry.get('path')}' listed in package.json not found below '{manifest.get('root-directory')}'")
    else:
        library_root = root / manifest.get("library", {}).get("directory", "")
        if not library_root.is_dir():
            errors.append(f"library directory '{manifest.get('library', {}).get('directory')}' not found")
        else:
            files = [f for f in package_files(root, manifest_file, manifest)[1:]]
            if not files:
                errors.append("the library directory contains no package files")
            # The device patterns must cover the devices handled by the headers, and each pattern must be used
            patterns = manifest.get("targets", {}).get("devices", [])
            devices = set()
            for f in files:
                if f.endswith((".h", ".inc", ".c", ".s")):
                    # Device macros in comments (e.g. documentation examples) are not device support
                    code = C_COMMENT.sub(" ", (root / f).read_text(encoding="utf-8", errors="replace"))
                    devices.update(DEVICE_MACRO.findall(code))
            if devices:
                uncovered = sorted(d for d in devices if not device_matches(d, patterns))
                unused = [p for p in patterns if not any(device_matches(d, [p]) for d in devices)]
                if uncovered:
                    errors.append(f"targets.devices does not cover {len(uncovered)} device(s) of the headers: {', '.join(uncovered[:10])}{' ...' if len(uncovered) > 10 else ''}")
                if unused:
                    errors.append(f"targets.devices pattern(s) matching no device of the headers: {', '.join(unused)}")
                if not uncovered and not unused:
                    print(f"targets.devices: {len(patterns)} pattern(s) cover the {len(devices)} device(s) of the headers")
            else:
                print("note: no device macros found in the library headers; targets.devices not checked")
    for cfg in manifest.get("config-files", []):
        template = cfg.get("template", "")
        if template and not (root / template).is_file():
            errors.append(f"config template '{template}' not found (paths are relative to the package root)")

    if errors:
        raise ToolError("\n".join(errors))
    print(f"package {manifest['name']} {manifest['version']} ({manifest['category']}, schema {schema}): OK")
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as f:
            f.write(f"id={manifest['name']}\nversion={normalize_version(manifest['version'])}\ncategory={manifest['category']}\nschema={schema}\n")


# --------------------------------------------------------------------------------------------------------------------
# build-package

def cmd_build_package(args):
    manifest_file, manifest = read_manifest_from_directory(args.directory)
    if manifest.get("package-schema") != 2:
        raise ToolError("build-package supports package schema 2 only (schema 1 packages are built with 'git archive')")
    root = Path(args.directory)
    files = package_files(root, manifest_file, manifest)
    # Reproducible archive: sorted entries, fixed time stamps and permissions
    with zipfile.ZipFile(args.output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in files:
            info = zipfile.ZipInfo(name, ZIP_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, (root / name).read_bytes())
    print(f"{args.output}: {len(files)} file(s), {Path(args.output).stat().st_size} bytes")


# --------------------------------------------------------------------------------------------------------------------
# add-version

def cmd_add_version(args):
    index = load_json(args.index)
    zip_path = Path(args.zip)
    manifest_name, manifest = read_manifest_from_zip(zip_path)
    errors = check_manifest(dict(manifest, _file=manifest_name), f"{zip_path.name}:{manifest_name}")
    if errors:
        raise ToolError("\n".join(errors))

    schema = manifest["package-schema"]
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
        "package-schema": schema,
    }
    if schema == 1:
        entry["min-app-version"] = normalize_version(manifest["min-app-version"])
        if manifest.get("compiler-requirements"):
            entry["compiler-requirements"] = manifest["compiler-requirements"]
    else:
        requirements = manifest.get("requirements", {})
        entry["min-app-version"] = range_minimum(requirements["app"]) if "app" in requirements else "0.0.0"
        toolchain = requirements.get("toolchain")
        if toolchain:
            # Kept for clients reading package schema 1 entries only
            minimum = range_minimum(toolchain["version"]) if "version" in toolchain else None
            entry["compiler-requirements"] = {"toolchain": toolchain.get("name", ""), "minimum-version": minimum or ""}
        if requirements:
            entry["requirements"] = requirements
        entry["targets"] = manifest.get("targets", {})
        entry["dependencies"] = manifest.get("dependencies", [])
    if args.release_notes:
        entry["release-notes"] = args.release_notes
    entry["yanked"] = False

    model["versions"].append(entry)
    model["versions"].sort(key=lambda v: semver_key(v["version"]), reverse=True)

    # The model information follows the newest version
    if model["versions"][0] is entry:
        model["label"] = manifest.get("label", model["label"])
        model["description"] = manifest.get("description", model["description"])
        if schema == 1:
            model["family"] = manifest.get("family", model["family"])
            model["subfamilies"] = manifest.get("subfamilies", model["subfamilies"])
        else:
            model["family"] = manifest.get("targets", {}).get("family", model["family"])
            model["subfamilies"] = []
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
        data, error = None, None
        # Network errors of the runners (e.g. TLS handshake timeouts) are retried
        for attempt in range(3):
            try:
                request = urllib.request.Request(v["url"], headers={"User-Agent": "powersmart-index-validator"})
                with urllib.request.urlopen(request, timeout=60) as response:
                    data = response.read()
                break
            except Exception as e:  # noqa: BLE001
                error = e
                if attempt < 2:
                    print(f"{label}: download attempt {attempt + 1} failed ({e}), retrying")
                    time.sleep(5 * (attempt + 1))
        if data is None:
            errors.append(f"{label}: download of '{v['url']}' failed: {error}")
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

    p = sub.add_parser("check-package", help="validate the package manifest of a component repository")
    p.add_argument("directory", help="package root (repository root)")
    p.add_argument("--tag", help="release tag to compare with the manifest version (e.g. 1.2.0 or v1.2.0)")
    p.add_argument("--tag-prefix", default="", help="prefix of the tag in shared repositories (e.g. 'p33a_rtos_r6g2-')")
    p.add_argument("--github-output", help="file to write the outputs id, version, category and schema to ($GITHUB_OUTPUT)")
    p.set_defaults(func=cmd_check_package)

    p = sub.add_parser("build-package", help="build the package ZIP (package schema 2)")
    p.add_argument("directory", help="package root (repository root)")
    p.add_argument("--output", required=True, help="ZIP file to write")
    p.set_defaults(func=cmd_build_package)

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
