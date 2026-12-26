#!/usr/bin/env python3
"""Phase 10 package catalog auto-fetch and runtime provider/model merge checks."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
CHECKS = []


def sha(data):
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def tree_sha(manifest_sha, dependencies, resources):
    lines = [f"manifest {manifest_sha}"]
    for dep in dependencies:
        lines.append(f"dependency {dep['id']}@{dep['version']} {dep['tree_sha256']}")
    for resource in resources:
        for file in resource["files"]:
            lines.append(f"resource {resource['kind']} {resource['id']} {file['target']} {file['sha256']}")
    lines.sort()
    return sha("\n".join(lines) + "\n")


def make_package(source, pid, version, dependencies, resources_spec):
    source.mkdir(parents=True, exist_ok=True)
    resources = []
    for kind, rid, target, payload in resources_spec:
        path = source / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        resources.append({"kind": kind, "id": rid, "files": [{"source": target, "target": target, "sha256": sha(payload)}]})
    manifest = {
        "format_version": 1,
        "id": pid,
        "version": version,
        "api_version": 1,
        "description": f"{pid} fixture",
        "dependencies": dependencies,
        "extensions": [],
        "resources": resources,
    }
    body = json.dumps(manifest, separators=(",", ":")).encode()
    manifest_path = source / "harness-package.json"
    manifest_path.write_bytes(body)
    manifest_sha = sha(body)
    digest = tree_sha(manifest_sha, dependencies, resources)
    return manifest_sha, digest


def check(name, condition, detail=""):
    assert condition, f"{name}: {detail}"
    CHECKS.append(name)


with tempfile.TemporaryDirectory(prefix="harness-pkg-phase10-") as td:
    root = Path(td)
    home = root / "home"
    config = root / "config"
    state = root / "state"
    ws = root / "ws"
    for p in (home, config, state, ws):
        p.mkdir(parents=True)
    env = os.environ.copy()
    env.update({
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(config),
        "XDG_STATE_HOME": str(state),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    })

    def run(*args, cwd=ws):
        return subprocess.run([str(BIN), *args], cwd=cwd, env=env, capture_output=True, timeout=30)

    dep_source = root / "sources/dep-pkg"
    dep_manifest, dep_tree = make_package(dep_source, "dep.pkg", "1.0.0", [], [])
    provider_body = json.dumps({"providers": {"acme": {"baseUrl": "http://127.0.0.1:9191/v1", "api": "openai-completions"}}}, separators=(",", ":")).encode()
    model_body = json.dumps({"models": [{"provider": "acme", "id": "m1", "name": "M1", "contextWindow": 16000, "maxTokens": 2048}]}, separators=(",", ":")).encode()
    main_source = root / "sources/main-pkg"
    dep_pin = {"id": "dep.pkg", "version": "1.0.0", "tree_sha256": dep_tree}
    main_manifest, main_tree = make_package(main_source, "main.pkg", "1.0.0", [dep_pin], [
        ("provider", "acme", "providers/acme.json", provider_body),
        ("model", "acme", "models/acme.json", model_body),
    ])
    missing_source = root / "sources/broken-pkg"
    missing_dep = {"id": "absent.pkg", "version": "1.0.0", "tree_sha256": "0" * 64}
    broken_manifest, broken_tree = make_package(missing_source, "broken.pkg", "1.0.0", [missing_dep], [])

    catalog_path = config / "harness" / "package-catalog.json"
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog = {
        "format_version": 1,
        "packages": [
            {"id": "dep.pkg", "version": "1.0.0", "source": str(dep_source), "manifest_sha256": dep_manifest, "tree_sha256": dep_tree},
            {"id": "main.pkg", "version": "1.0.0", "source": str(main_source), "manifest_sha256": main_manifest, "tree_sha256": main_tree},
            {"id": "broken.pkg", "version": "1.0.0", "source": str(missing_source), "manifest_sha256": broken_manifest, "tree_sha256": broken_tree},
        ],
    }
    catalog_path.write_text(json.dumps(catalog))

    r = run("package", "install", "broken.pkg@1.0.0", "--json")
    check("catalog dependency auto-fetch fails closed for missing dependency", r.returncode == 1 and b"absent.pkg" in r.stderr, (r.returncode, r.stdout, r.stderr))
    lock_after_fail = json.loads(run("package", "list", "--json").stdout)
    check("failed dependency prefetch leaves no package behind", lock_after_fail["packages"] == [], lock_after_fail)

    r = run("package", "install", "main.pkg@1.0.0", "--json")
    check("catalog auto-fetch resolves spec without --catalog", r.returncode == 0, (r.returncode, r.stdout, r.stderr))
    lock = json.loads(r.stdout)
    ids = sorted(row["id"] for row in lock["packages"])
    check("catalog auto-fetch installs missing exact dependency first", ids == ["dep.pkg", "main.pkg"], ids)
    check("catalog-pinned install records catalog source", all(row["source_kind"] == "catalog" for row in lock["packages"]), lock["packages"])

    listed = run("models", "--provider", "acme", "--json")
    rows = json.loads(listed.stdout) if listed.returncode == 0 else []
    merged = [row for row in rows if row.get("id") == "m1"]
    check("package provider/model data merges into runtime model catalog",
          listed.returncode == 0 and len(merged) == 1 and merged[0].get("source") == "package"
          and merged[0].get("contextWindow") == 16000, (listed.returncode, listed.stdout, listed.stderr, rows))

    # Catalog update auto-fetch without a source or catalog flag.
    updated_manifest, updated_tree = make_package(main_source, "main.pkg", "1.1.0", [dep_pin], [
        ("provider", "acme", "providers/acme.json", provider_body),
        ("model", "acme", "models/acme.json", model_body),
    ])
    catalog["packages"][1].update({"version": "1.1.0", "manifest_sha256": updated_manifest, "tree_sha256": updated_tree})
    catalog_path.write_text(json.dumps(catalog))
    r = run("package", "update", "main.pkg", "--json")
    lock = json.loads(r.stdout) if r.returncode == 0 else {}
    updated = [row for row in lock.get("packages", []) if row["id"] == "main.pkg"]
    check("catalog auto-fetch updates installed package without source argument",
          r.returncode == 0 and len(updated) == 1 and updated[0]["version"] == "1.1.0", (r.returncode, r.stdout, r.stderr))

print(f"ok: {len(CHECKS)} package phase 10 integration checks")
