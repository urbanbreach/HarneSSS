#!/usr/bin/env python3
"""Scoped end-to-end checks for cli.subcommands and update.diagnostics.

Usage: python3 tests/update_diagnostics_integration.py ./harness
"""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from harness_support import (
    check as support_check,
    isolated_env,
    run_checked,
    sha256_hex as sha,
    write_release_lock,
)

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
MANAGER = BIN.with_name(BIN.name + "-manager")
REPO = Path(__file__).resolve().parent.parent
EVIDENCE = os.environ.get("HARNESS_EVIDENCE_DIR")
TMP = tempfile.TemporaryDirectory(prefix="harness update diagnostics ", dir="/tmp")
ROOT = Path(TMP.name)
CHECKS = []
GOLDENS = {}
CANARY = "update-diagnostics-canary-secret"


def check(name, condition, detail=None):
    support_check(name, condition, detail, checks=CHECKS, flush=True)


class Case:
    def __init__(self, label, agent=None):
        self.root = ROOT / f"{label} with spaces"
        self.config = self.root / "config home"
        self.home = self.root / "home"
        self.state = self.root / "state"
        self.workspace = self.root / "workspace"
        for directory in (self.root, self.config, self.home, self.state, self.workspace):
            directory.mkdir(parents=True, exist_ok=True)
        self.env = isolated_env(
            self.root, config="config home",
            extra={"HARNESS_MANAGER": str(MANAGER), "HARNESS_RELEASE_LOCK": str(REPO / "release.lock")})
        if agent is not None:
            self.config = agent
            self.env["HARNESS_AGENT_DIR"] = str(agent)

    def run(self, *args, env=None, code=0, cwd=None, timeout=40):
        return run_checked([BIN, *args], cwd=cwd or self.root, env=env or self.env,
                           timeout=timeout, code=code, limit=1200)

    def json_run(self, *args, env=None, code=0, cwd=None):
        result = self.run(*args, env=env, code=code, cwd=cwd)
        return json.loads(result.stdout)


def write_package(source, pid, version, prompt_body="DEMO_BODY\n"):
    if source.exists():
        shutil.rmtree(source)
    (source / "prompts").mkdir(parents=True)
    prompt = f"---\ndescription: {pid} prompt\n---\n{prompt_body}".encode()
    (source / "prompts/demo.md").write_bytes(prompt)
    manifest = {
        "format_version": 1,
        "id": pid,
        "version": version,
        "api_version": 1,
        "description": f"{pid} {version}",
        "dependencies": [],
        "extensions": [],
        "resources": [{
            "kind": "prompt",
            "id": "demo",
            "files": [{"source": "prompts/demo.md", "target": "prompts/demo.md", "sha256": sha(prompt)}],
        }],
    }
    (source / "harness-package.json").write_text(json.dumps(manifest, separators=(",", ":")))
    return manifest


def write_catalog(path, rows):
    path.write_text(json.dumps({"format_version": 1, "packages": rows}, separators=(",", ":")))
    return path


def install_package(case, source):
    return case.json_run("package", "install", str(source), "--json")


def package_pins(case, source):
    return install_package(case, source)["packages"][0]


def write_user_config(path, *, theme=True, **extra):
    row = {"provider": "openai", "model": "diag-model", "api_key": CANARY}
    if theme:
        row["theme"] = "dark"
    row.update(extra)
    path.write_text(json.dumps(row, separators=(",", ":")))


try:
    # ---- version and changelog consistency --------------------------------
    base = Case("version")
    version_flag = base.run("--version").stdout.decode()
    check("--version, -v, and version agree", version_flag == "harness 0.1.0\n"
          and base.run("-v").stdout.decode() == version_flag
          and base.run("version").stdout.decode() == version_flag)
    version_json = base.json_run("version", "--json")
    check("version --json is structured and matches status version",
          version_json == {"name": "harness", "version": "0.1.0", "runtime": "blood"}
          and base.json_run("status", "--json")["version"] == version_json["version"], version_json)
    check("changelog surface reports the release version",
          "0.1.0" in base.run("changelog").stdout.decode()
          and base.json_run("changelog", "--json")["version"] == "0.1.0"
          and "CHANGELOG" in base.json_run("changelog", "--json")["changelog"].upper())
    check("changelog --json emits one document and rejects unknown flags",
          base.run("changelog", "--bogus", code=2).stdout == b"")
    status_text = base.run("status").stdout.decode()
    status_json = base.json_run("status", "--json")
    check("text status agrees with version, installer, package, and release state",
          status_text.startswith("version: harness 0.1.0\n")
          and "installer: absent" in status_text
          and "packages: 0" in status_text
          and "release: version=0.1.0" in status_text
          and status_json["version"] == "0.1.0", status_text)
    check("status --help documents both output modes and rejects unknown flags",
          "status [--json]" in base.run("status", "--help").stdout.decode()
          and base.run("status", "--bogus", code=2).stdout == b""
          and base.run("status", "--bogus", code=2).stderr.startswith(b"usage: harness status"))
    GOLDENS["version"] = {"version": version_flag, "json": version_json, "status_text": status_text}

    # ---- --agent-dir isolation --------------------------------------------
    agent = Case("agent dir")
    agent_dir = agent.root / "isolated agent dir"
    no_agent_env = dict(agent.env)
    no_agent_env.pop("HARNESS_AGENT_DIR", None)
    installed = agent.json_run("--agent-dir", str(agent_dir), "install", "--yes", "--json", "--profile", "minimal",
                               env=no_agent_env)
    check("--agent-dir install writes private state under the agent directory",
          installed["ok"] is True
          and (agent_dir / "installer/config.json").exists()
          and not (agent.config / "harness/installer/config.json").exists(), installed)
    doctor = agent.json_run("--agent-dir", str(agent_dir), "doctor", "--json", env=no_agent_env)
    status = agent.json_run("--agent-dir", str(agent_dir), "status", "--json", env=no_agent_env)
    inspect = agent.json_run("--agent-dir", str(agent_dir), "config", "--inspect", "--json", env=no_agent_env)
    check("--agent-dir doctor/status/config inspection share the isolated state",
          doctor["ok"] is True and doctor["config_present"] is True
          and status["installer"]["present"] is True and status["installer"]["profile"] == "minimal"
          and inspect["agent_dir"] == str(agent_dir) and inspect["installer"]["profile"] == "minimal",
          {"doctor": doctor, "status": status, "inspect": inspect["agent_dir"]})
    trailing = agent.run("--agent-dir", str(agent_dir), "status", "--json", env=no_agent_env)
    trailing_after = agent.run("status", "--json", "--agent-dir", str(agent_dir), env=no_agent_env)
    check("--agent-dir is accepted before or after a subcommand",
          trailing.stdout == trailing_after.stdout and json.loads(trailing_after.stdout) == status,
          trailing_after.stderr)
    check("--agent-dir rejects a missing or invalid directory",
          agent.run("--agent-dir", code=2, env=no_agent_env).stderr.startswith(b"harness: --agent-dir")
          and agent.run("--agent-dir", "/", "status", "--json", code=2, env=no_agent_env).stdout == b"")
    GOLDENS["agent_dir"] = {"status": status, "doctor": doctor, "config_inspect": inspect}

    # ---- top-level install source separation ------------------------------
    pkg = Case("install separation")
    src_v1 = pkg.root / "source v1"
    write_package(src_v1, "demo", "1.0.0", "DEMO_V1\n")
    installed_pkg = pkg.json_run("install", str(src_v1), "--json")
    check("top-level install SOURCE routes to package management without installer state",
          installed_pkg["packages"][0]["id"] == "demo"
          and (pkg.config / "harness/packages/demo/prompts/demo.md").exists()
          and not (pkg.config / "harness/installer/config.json").exists(), installed_pkg)
    plan = pkg.json_run("install", "--dry-run", "--json", "--profile", "minimal")
    check("installer flags remain the composition wizard",
          plan["profile"] == "minimal" and plan["ok"] is True and "packages" not in plan)
    mixed = pkg.run("install", str(src_v1), "--dry-run", code=2)
    check("mixed installer flags and package sources fail closed",
          b"package sources use harness package install" in mixed.stderr and mixed.stdout == b"")
    help_text = pkg.run("install", "--help").stdout.decode()
    check("install --help documents source separation",
          help_text.startswith("usage: harness install") and "harness package install" in help_text)
    check("extension install remains separate from package and installer install",
          pkg.run("extension", "install", code=2).returncode == 2)
    GOLDENS["install"] = {"package": installed_pkg, "plan": plan}

    # ---- top-level remove/list/config aliases ------------------------------
    top_list = pkg.json_run("list", "--json")
    ext_list = pkg.json_run("extension", "discover", "--json")
    pkg_list = pkg.json_run("list", "--packages", "--json")
    check("legacy list stays extension discover while list --packages reads package state",
          top_list == ext_list and "packages" not in top_list
          and pkg_list["packages"][0]["id"] == "demo", {"top": top_list, "packages": pkg_list})
    bare_config = pkg.run("config", code=2)
    extension_config = pkg.run("extension", "config", code=2)
    check("bare config alias stays extension config usage",
          bare_config.stderr == extension_config.stderr)
    removed = pkg.json_run("remove", "demo", "--json")
    check("top-level remove removes an installed package",
          removed["packages"] == [] and not (pkg.config / "harness/packages/demo").exists())
    pkg.run("package", "install", str(src_v1), "--json")
    uninstalled = pkg.json_run("uninstall", "demo", "--json")
    check("top-level uninstall removes an installed package",
          uninstalled["packages"] == [])
    missing = pkg.run("uninstall", "missing", "--json", code=1)
    canonical_missing = pkg.run("extension", "remove", "missing", "--json", code=1)
    check("missing top-level removal keeps extension remove error hygiene",
          missing.stdout == canonical_missing.stdout == b""
          and missing.stderr == canonical_missing.stderr)

    # ---- update self boundary ---------------------------------------------
    self_case = Case("update self")
    up_to_date = self_case.json_run("update", "--self", "--json")
    check("self-update reports the pinned release as up to date",
          up_to_date["ok"] is True and up_to_date["updated"] is False
          and up_to_date["current"] == "0.1.0" and up_to_date["latest"] == "0.1.0", up_to_date)
    check("self-update aliases and --check stay consistent",
          "already up to date" in self_case.run("update", "self").stdout.decode()
          and self_case.json_run("update", "--check", "--json")["ok"] is True
          and self_case.run("update", "--force", "--json", code=1).returncode == 1)
    offline_self = self_case.json_run("update", "--offline", "--json")
    check("offline self-update reports local release metadata without network",
          offline_self["ok"] is True and offline_self["offline"] is True
          and offline_self["release"]["present"] is True
          and offline_self["release"]["version"] == "0.1.0"
          and offline_self["components"] == [], offline_self)
    offline_models = self_case.run("update", "--models", "--offline", code=1)
    check("offline update refuses network-only model refresh without stdout",
          offline_models.stdout == b"" and b"--offline" in offline_models.stderr, offline_models)
    newer_lock = write_release_lock(
        self_case.root / "newer release.lock", "harness-0.2.0-linux-x86_64-v3.tar.gz",
        "a" * 64, "https://example.invalid/harness.tar.gz", version="0.2.0")
    newer_env = dict(self_case.env, HARNESS_RELEASE_LOCK=str(newer_lock))
    available = self_case.json_run("update", "--check", "--json", env=newer_env)
    offline_available = self_case.json_run("update", "--offline", "--check", "--json", env=newer_env)
    failed = self_case.run("update", "--self", "--json", env=newer_env, code=1)
    failed_json = json.loads(failed.stdout)
    check("newer release metadata is reported and self replacement fails closed",
          available["ok"] is True and available["available"] is True and available["latest"] == "0.2.0"
          and failed_json["ok"] is False and failed_json["updated"] is False
          and b"bootstrap.sh" in failed_json["message"].encode(), failed_json)
    check("offline check reports newer local metadata and metadata source fields",
          offline_available["offline"] is True and offline_available["available"] is True
          and offline_available["release"]["update_available"] is True
          and offline_available["release"]["platform"] == "linux-x86_64-v3"
          and "url" not in json.dumps(offline_available["release"]), offline_available)
    check("bare update preserves the legacy extension alias usage",
          self_case.run("update", code=2).stderr.startswith(b"usage: harness extension "))
    check("update help and conflicting targets use usage exit 2",
          self_case.run("update", "--help").stdout.decode().startswith("usage: harness update")
          and self_case.run("update", "--all", "--self", code=2).stdout == b""
          and self_case.run("update", "--models", "--self", code=2).stdout == b"")
    GOLDENS["update_self"] = {"up_to_date": up_to_date, "available": available, "newer": failed_json}

    # ---- update from recorded source and catalog ---------------------------
    upd = Case("update packages")
    v1 = upd.root / "demo source"
    write_package(v1, "demo", "1.0.0", "DEMO_V1\n")
    install_package(upd, v1)
    write_package(v1, "demo", "2.0.0", "DEMO_V2\n")
    updated_json = upd.json_run("update", "--extensions", "--json")
    check("update --extensions refreshes installed local packages from recorded origin",
          updated_json["ok"] is True and updated_json["updated"][0]["id"] == "demo"
          and updated_json["updated"][0]["from"] == "1.0.0" and updated_json["updated"][0]["to"] == "2.0.0"
          and json.loads((upd.config / "harness/packages/lock.json").read_text())["packages"][0]["version"] == "2.0.0",
          updated_json)
    noop = upd.json_run("update", "--extensions", "--json")
    check("repeat update reports unchanged package state",
          noop["ok"] is True and noop["updated"][0]["changed"] is False, noop)
    check("single-source update keeps package identity",
          upd.json_run("update", str(v1), "--json")["updated"][0]["changed"] is False)
    check("catalog update requires a catalog target",
          upd.run("update", "--version", "2.0.0", code=2).stdout == b"")

    catalog_case = Case("update catalog")
    c1 = catalog_case.root / "cat demo v1"
    write_package(c1, "catdemo", "1.0.0", "CAT_V1\n")
    install_package(catalog_case, c1)
    c2 = catalog_case.root / "cat demo v2"
    write_package(c2, "catdemo", "2.0.0", "CAT_V2\n")
    hash_case = Case("catalog hash")
    hrow = package_pins(hash_case, c2)
    store = catalog_case.root / "catalog store"
    shutil.copytree(c2, store)
    catalog_path = write_catalog(catalog_case.root / "package-catalog.json", [{
        "id": "catdemo", "version": "2.0.0", "source": "catalog store",
        "manifest_sha256": hrow["manifest_sha256"], "tree_sha256": hrow["tree_sha256"],
    }])
    cat_updated = catalog_case.json_run("update", "--catalog", str(catalog_path), "--json")
    check("update --catalog reconciles installed packages from verified catalog pins",
          cat_updated["ok"] is True
          and cat_updated["updated"][0]["to"] == "2.0.0"
          and (catalog_case.config / "harness/packages/catdemo/prompts/demo.md").read_text().endswith("CAT_V2\n"),
          cat_updated)
    check("update --catalog ID@VERSION form accepts explicit target",
          catalog_case.json_run("update", "--catalog", str(catalog_path), "catdemo@2.0.0", "--json")["ok"] is True)
    all_json = upd.json_run("update", "--all", "--json")
    check("update --all combines self check and package updates in one JSON document",
          all_json["ok"] is True and all_json["self"]["ok"] is True and "packages" in all_json, all_json)
    GOLDENS["update_packages"] = {"extensions": updated_json, "noop": noop, "catalog": cat_updated}

    # ---- doctor/status/config inspection consistency -----------------------
    diag = Case("diagnostics")
    diag.json_run("install", "--yes", "--json", "--profile", "minimal")
    src = diag.root / "diag pkg"
    write_package(src, "diag", "1.0.0", "DIAG_V1\n")
    install_package(diag, src)
    user_cfg = diag.config / "harness/config.json"
    user_cfg.parent.mkdir(parents=True, exist_ok=True)
    write_user_config(user_cfg)
    user_cfg.chmod(0o600)
    doctor = diag.json_run("doctor", "--json")
    check("doctor reports healthy installer, extension, content, package, and user config state",
          doctor["ok"] is True and doctor["package_issues"] == [] and doctor["issues"] == [], doctor)
    status = diag.json_run("status", "--json")
    check("status remains consistent with the installer profile",
          status["installer"]["profile"] == "minimal" and status["version"] == "0.1.0", status)
    diag_status_text = diag.run("status").stdout.decode()
    check("text status reflects installer, package, and release state",
          "installer: present profile=minimal" in diag_status_text
          and "packages: 1" in diag_status_text
          and "release: version=0.1.0" in diag_status_text
          and "offline_metadata=local" in diag_status_text, diag_status_text)
    check("doctor exposes redacted release metadata",
          doctor["release"]["present"] is True and doctor["release"]["version"] == "0.1.0"
          and "url" not in json.dumps(doctor["release"]), doctor.get("release"))
    inspect = diag.json_run("config", "--inspect", "--json")
    raw = json.dumps(inspect)
    check("config inspection reports redacted user, installer, and package state",
          inspect["ok"] is True and inspect["installer"]["profile"] == "minimal"
          and inspect["user"]["present"] is True and inspect["user"]["api_key_present"] is True
          and inspect["user"]["theme"] == "dark"
          and inspect["packages"][0]["id"] == "diag"
          and inspect["release"]["present"] is True and inspect["release"]["version"] == "0.1.0"
          and "url" not in json.dumps(inspect["release"])
          and CANARY not in raw, inspect)
    secret_lock = write_release_lock(
        diag.root / "secret release.lock", "harness-0.2.0-linux-x86_64-v3.tar.gz",
        "b" * 64, f"https://user:{CANARY}@example.invalid/harness.tar.gz", version="0.2.0")
    secret_env = dict(diag.env, HARNESS_RELEASE_LOCK=str(secret_lock))
    secret_doctor = diag.json_run("doctor", "--json", env=secret_env)
    secret_inspect = diag.json_run("config", "--inspect", "--json", env=secret_env)
    secret_status = diag.run("status", env=secret_env)
    secret_update = diag.json_run("update", "--offline", "--check", "--json", env=secret_env)
    check("release URL credentials never appear in redacted diagnostics",
          CANARY not in json.dumps(secret_doctor) + json.dumps(secret_inspect)
          + secret_status.stdout.decode() + json.dumps(secret_update)
          and secret_update["release"]["update_available"] is True, secret_update)
    check("config inspection text includes release summary",
          "release: version=0.1.0" in diag.run("config", "--inspect").stdout.decode())
    inspect_result = diag.run("config", "--inspect")
    check("config inspection text and --json surface truthfully",
          CANARY not in inspect_result.stdout.decode()
          and "installer: present profile=minimal" in inspect_result.stdout.decode()
          and "packages: 1" in inspect_result.stdout.decode())
    check("config inspection rejects unknown flags with usage hygiene",
          diag.run("config", "--inspect", "--bogus", code=2).stdout == b"")
    GOLDENS["diagnostics"] = {"doctor": doctor, "status": status, "config_inspect": inspect}

    payload = diag.config / "harness/packages/diag/prompts/demo.md"
    original = payload.read_bytes()
    payload.write_bytes(b"tampered\n")
    bad_doctor = diag.json_run("doctor", "--json", code=1)
    check("doctor reports package payload tamper without repairing it",
          bad_doctor["ok"] is False and bad_doctor["package_issues"]
          and any("package" in issue for issue in bad_doctor["issues"])
          and payload.read_bytes() == b"tampered\n", bad_doctor["package_issues"])
    payload.write_bytes(original)
    write_user_config(user_cfg, theme=False, unknown=True)
    bad_user = diag.json_run("doctor", "--json", code=1)
    bad_inspect = diag.json_run("config", "--inspect", "--json", code=1)
    check("doctor and config inspection both fail closed on invalid user config without leaking secrets",
          any("user config" in issue for issue in bad_user["issues"])
          and bad_inspect["ok"] is False and bad_inspect["user"]["valid"] is False
          and CANARY not in json.dumps(bad_user) + json.dumps(bad_inspect), bad_inspect["issues"])
    write_user_config(user_cfg)
    user_cfg.chmod(0o644)
    mode_doctor = diag.json_run("doctor", "--json", code=1)
    check("doctor and config inspection refuse unsafe user config mode",
          any("user config" in issue for issue in mode_doctor["issues"])
          and diag.json_run("config", "--inspect", "--json", code=1)["user"]["valid"] is False)
    user_cfg.chmod(0o600)
    diag.json_run("doctor", "--json")
    check("doctor text reports release metadata consistently",
          "release: version=0.1.0" in diag.run("doctor").stdout.decode())

    if EVIDENCE:
        path = Path(EVIDENCE)
        path.mkdir(parents=True, exist_ok=True)
        (path / "cli-subcommands-update-goldens.json").write_text(json.dumps(GOLDENS, indent=2) + "\n")
        (path / "update-diagnostics-integration.json").write_text(json.dumps({"ok": True, "checks": CHECKS}, indent=2) + "\n")
    print(f"ok: {len(CHECKS)} update diagnostics checks")
finally:
    TMP.cleanup()
