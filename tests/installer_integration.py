"""E2E tests for the local-first catalog/installer/doctor increment.

Usage: python3 tests/installer_integration.py ./harness

No live network or real credentials are used. The only HTTP target is an
loopback fixture with a fake credential. Curated entry artifacts are Linux
x86-64 ELF files; no other platform is claimed. All catalog, manifest, artifact,
config, and tool paths contain spaces on purpose.
"""
import json
import os
from pathlib import Path
import select
import stat
import subprocess
import sys
import tempfile
import time

from harness_support import (
    check as support_check,
    expect,
    isolated_env,
    run_process,
    save_evidence,
    sha256_hex as sha256_of,
    write_stub,
)

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))
from web_search_oracle import compact, fake_response
from web_search_server import WebServer

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "harness")
MANAGER = BIN + "-manager"
PREFIX = Path(MANAGER).parent
CURATED = PREFIX / "catalog"
EVIDENCE = os.environ.get("HARNESS_EVIDENCE_DIR")
TMP = tempfile.TemporaryDirectory(prefix="harness installer ", dir="/tmp")
ROOT = Path(TMP.name)
CONFIG = ROOT / "config home with spaces"
FAKEBIN = ROOT / "fake bin with spaces"
CATDIR = ROOT / "catalog dir with spaces"
HOME = ROOT / "home with spaces"
for directory in (CONFIG, FAKEBIN, CATDIR, HOME):
    directory.mkdir(parents=True, exist_ok=True)
CHECKS = []
FIXTURE_ID = 0
CASE_ID = 0
SECRETS = ("canary-secret-value-123", "installer-loopback-canary", "config-canary-secret")
BASE_ENV = {
    "PATH": str(FAKEBIN),
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
    "HOME": str(HOME),
    "XDG_CONFIG_HOME": str(CONFIG),
    "XDG_STATE_HOME": str(ROOT / "state with spaces"),
    "HARNESS_MANAGER": MANAGER,
}
def backend(backend_id, kind="tool", tool="", min_version=""):
    return {"id": backend_id, "kind": kind, "tool": tool, "min_version": min_version}


CAPS = [
    {"id": "search", "backends": [backend("native", "native"), backend("ripgrep", tool="rg", min_version="14.0.0"), backend("off", "none")]},
    {"id": "find", "backends": [backend("native", "native"), backend("fd", tool="fd", min_version="10.5.2"), backend("off", "none")]},
    {"id": "json", "backends": [backend("native", "native"), backend("jq", tool="jq", min_version="1.8.0"), backend("off", "none")]},
    {"id": "pick", "backends": [backend("native", "native"), backend("fzf", tool="fzf", min_version="0.50.0"), backend("off", "none")]},
    {"id": "diff", "backends": [backend("native", "native"), backend("git", tool="git", min_version="2.40.0"), backend("off", "none")]},
    {"id": "web-search", "backends": [backend("off", "none"), backend("curl", tool="curl", min_version="8.0.0")]},
]


def _runner(binary):
    def run(*args, env=None, stdin=b"", cwd=ROOT):
        return run_process([binary, *args], cwd=cwd, env=env or BASE_ENV, timeout=40, input=stdin)
    return run


run_manager = _runner(MANAGER)
run_core = _runner(BIN)


def safe_detail(value):
    text = repr(value)
    for secret in SECRETS:
        text = text.replace(secret, "<redacted>")
    return text


def check(name, condition, detail=None):
    support_check(name, condition, detail, checks=CHECKS, formatter=safe_detail)


def ok(result, code=0):
    return expect(result, code, formatter=safe_detail)


def outcome(result):
    return (result.returncode, result.stdout, result.stderr)


def plan_of(result, code=0):
    return json.loads(ok(result, code).stdout)


def dry_plan(env, profile="custom", *, code=0, **kwargs):
    return plan_of(install(env, profile, dry_run=True, **kwargs), code)


def doctor_check(label, env, predicate, *, code=1, core=False, extra=()):
    result = ok((run_core if core else run_manager)("doctor", "--json", *extra, env=env), code)
    check(label, predicate(result, json.loads(result.stdout)), result.stdout)
    return result


def save(name, data):
    save_evidence(EVIDENCE, name, data)


def make_tool(name, line):
    return write_stub(FAKEBIN, name, "echo '" + line + "'\n")


def drop_tool(name):
    (FAKEBIN / name).unlink(missing_ok=True)


def install_all_tools():
    tools = {"rg": "ripgrep 14.1.0", "fd": "fd 10.5.2", "stat": "stat (GNU coreutils) 9.12",
             "jq": "jq-1.8.2", "fzf": "0.55.0 (devel)", "git": "git version 2.56.1",
             "curl": "curl 8.23.0 (x86_64-pc-linux-gnu)"}
    for name, line in tools.items():
        make_tool(name, line)


def fresh_env(label):
    global CASE_ID
    CASE_ID += 1
    root = ROOT / f"{CASE_ID} {label} with spaces"
    config = root / "config home"
    home = root / "home"
    state = root / "state"
    for directory in (config, home, state):
        directory.mkdir(parents=True, exist_ok=True)
    return isolated_env(root, config="config home", state="state", base=BASE_ENV)


def config_path(env):
    return Path(env["XDG_CONFIG_HOME"]) / "harness" / "installer" / "config.json"


def extension_root(env):
    return Path(env["XDG_CONFIG_HOME"]) / "harness" / "extensions"


def lock_path(env):
    return extension_root(env) / "lock.json"


def read_config(env):
    return json.loads(config_path(env).read_text())


def read_lock(env):
    path = lock_path(env)
    return json.loads(path.read_text()) if path.exists() else {"format_version": 1, "extensions": []}


def lock_row(env, pid):
    return next((row for row in read_lock(env)["extensions"] if row["manifest"]["id"] == pid), None)


def selections_map(config):
    return {row["capability"]: row["backend"] for row in config["selections"]}


def state_bytes(env):
    return (config_path(env).read_bytes(), lock_path(env).read_bytes())


def write_config_bytes(env, data, mode=0o600):
    path = config_path(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)


def write_config(env, profile, selections, plugins=None):
    row = {
        "format_version": 1,
        "profile": profile,
        "selections": [{"capability": cap, "backend": backend} for cap, backend in selections],
        "plugins": plugins or [],
    }
    write_config_bytes(env, json.dumps(row, separators=(",", ":")).encode())
    return row


def write_empty_lock(env):
    path = lock_path(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'{"format_version":1,"extensions":[]}')
    path.chmod(0o600)
    return path.read_bytes()


def make_plugin(pid, version, content, project=False, dependencies=None,
                capabilities=None, permissions=None, sha_override=None,
                manifest_sha_override=None, manifest_updates=None):
    global FIXTURE_ID
    FIXTURE_ID += 1
    source = CATDIR / "fixture sources" / f"{FIXTURE_ID} {pid} {version} with spaces"
    entry = source / "bin" / "plugin binary"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_bytes(content)
    entry.chmod(0o755)
    manifest_row = {
        "id": pid,
        "version": version,
        "api_version": 1,
        "entry_point": "bin/plugin binary",
        "capabilities": capabilities or ["echo"],
        "permissions": permissions or [],
        "dependencies": dependencies or [],
        "sha256": sha256_of(entry),
        "config_schema": {"type": "object", "properties": {}},
    }
    if manifest_updates:
        manifest_row.update(manifest_updates)
    manifest = source / "manifest.json"
    manifest.write_bytes(json.dumps(manifest_row, separators=(",", ":")).encode())
    manifest.chmod(0o644)
    return {
        "id": pid,
        "version": version,
        "manifest": manifest.relative_to(CATDIR).as_posix(),
        "artifact": entry.relative_to(CATDIR).as_posix(),
        "sha256": sha_override or sha256_of(entry),
        "manifest_sha256": manifest_sha_override or sha256_of(manifest),
        "project": project,
    }


def manifest_path(row):
    return CATDIR / row["manifest"]


def artifact_path(row):
    return CATDIR / row["artifact"]


def write_catalog(path, plugins, capabilities=None):
    path.write_text(json.dumps(
        {"format_version": 1, "capabilities": capabilities or CAPS, "plugins": plugins},
        separators=(",", ":")))
    return path


def make_manager_copy(name):
    path = ROOT / "manager copies" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(Path(MANAGER).read_bytes())
    path.chmod(0o755)
    return path


def install_args(profile="custom", catalog=None, plugins=(), sets=(), extra=(), yes=True, dry_run=False):
    args = ["install", "--json", "--profile", profile]
    if dry_run:
        args.append("--dry-run")
    if yes:
        args.append("--yes")
    if catalog is not None:
        args.extend(["--catalog", str(catalog)])
    for pin in plugins:
        args.extend(["--plugin", pin])
    for selection in sets:
        args.extend(["--set", selection])
    args.extend(extra)
    return args


def install(env, profile="custom", catalog=None, plugins=(), sets=(), extra=(), yes=True, dry_run=False, core=False):
    return (run_core if core else run_manager)(
        *install_args(profile, catalog, plugins, sets, extra, yes, dry_run), env=env)


def install_plugin_plan(env, row, catalog_name, pin, *, code=0, **kwargs):
    catalog = write_catalog(CATDIR / catalog_name, [row])
    return plan_of(install(env, "custom", catalog, (pin,), **kwargs), code)


def item(plan, capability):
    return next(row for row in plan["items"] if row["capability"] == capability)


def wait_for_prompt(process, timeout=20):
    marker = b"harness install: apply this plan? [y/N]\n"
    data = b""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if marker in data:
            return data
        ready, _, _ = select.select([process.stderr], [], [], 0.1)
        if ready:
            chunk = os.read(process.stderr.fileno(), 1)
            if chunk:
                data += chunk
                continue
        if process.poll() is not None:
            break
    out, rest = process.communicate(timeout=2)
    raise AssertionError(safe_detail(("installer did not reach confirmation", process.returncode, data + rest, out)))


def start_interactive(env, catalog, pin, sets=()):
    args = [MANAGER, *install_args(catalog=catalog, plugins=(pin,) if pin else (), sets=sets, yes=False)]
    process = subprocess.Popen(args, cwd=ROOT, env=env, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    prefix = wait_for_prompt(process)
    return process, prefix


def finish_interactive(process, prefix, answer=b"y\n"):
    process.stdin.write(answer)
    process.stdin.close()
    process.stdin = None
    out, rest = process.communicate(timeout=20)
    return subprocess.CompletedProcess(process.args, process.returncode, out, prefix + rest)


def tamper_case(label, mutate):
    env = fresh_env(label)
    row = make_plugin("tamper", "1.0.0", b"verified-entry\n")
    catalog = write_catalog(CATDIR / f"{label} catalog.json", [row])
    process, prefix = start_interactive(env, catalog, "tamper@1.0.0")
    try:
        mutate(row)
        result = finish_interactive(process, prefix)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
        manifest_path(row).chmod(0o644)
    check(f"post-plan tamper is rejected: {label}", result.returncode == 1, result.stderr)
    check(f"post-plan tamper installs nothing: {label}",
          not config_path(env).exists() and lock_row(env, "tamper") is None
          and not (extension_root(env) / "tamper").exists(), read_lock(env))


try:
    print("curated artifact boundary: Linux x86-64 ELF only; no other platform is claimed")
    install_all_tools()

    # ---- catalog: real curated pins, strict local decoding -----------------
    result = ok(run_manager("catalog", "--json", cwd=Path("/")))
    catalog = json.loads(result.stdout)
    core_catalog = ok(run_core("catalog", "--json", cwd=Path("/")))
    check("bare core catalog is independent of caller cwd", json.loads(core_catalog.stdout) == catalog)
    check("default catalog has eight capabilities and two real curated plugins",
          [c["id"] for c in catalog["capabilities"]] == ["search", "find", "json", "pick", "diff", "codemode", "mcp", "web-search"]
          and [p["id"] for p in catalog["plugins"]] == ["echo", "web-search"], catalog)
    for plugin in catalog["plugins"]:
        source_manifest = CURATED / plugin["manifest"]
        source_entry = CURATED / plugin["artifact"]
        manifest_row = json.loads(source_manifest.read_text())
        check(f"curated pin matches exact files: {plugin['id']}",
              plugin["sha256"] == sha256_of(source_entry)
              and plugin["manifest_sha256"] == sha256_of(source_manifest)
              and manifest_row["api_version"] == 1
              and manifest_row["sha256"] == plugin["sha256"]
              and manifest_row["id"] == plugin["id"]
              and manifest_row["version"] == plugin["version"], plugin)
    check("curated manifests declare real capabilities and permissions",
          json.loads((CURATED / "plugins/echo/1.0.0/manifest.json").read_text())["permissions"] == []
          and json.loads((CURATED / "plugins/web-search/1.0.0/manifest.json").read_text())["permissions"] == ["network"])
    check("catalog offers modern backends only",
          [b["id"] for b in catalog["capabilities"][0]["backends"]] == ["native", "ripgrep", "off"]
          and all("off" in [b["id"] for b in capability["backends"]] for capability in catalog["capabilities"])
          and [b["id"] for b in catalog["capabilities"][5]["backends"]] == ["native", "off"]
          and [b["id"] for b in catalog["capabilities"][-1]["backends"]] == ["off", "curl"])

    demo = make_plugin("demo", "1.0.0", b"demo-entry\n")
    fixture = write_catalog(CATDIR / "catalog.json", [demo])
    loaded = ok(run_manager("catalog", "--json", "--catalog", fixture))
    check("local catalog loads dual-pinned manifest and artifact",
          json.loads(loaded.stdout)["plugins"][0]["manifest_sha256"] == demo["manifest_sha256"])
    ok(run_manager("catalog", "--json", "--catalog", "https://example.invalid/catalog.json"), 1)
    check("network catalog is default-denied", True)
    malformed = CATDIR / "malformed.json"
    malformed.write_text("{not json")
    ok(run_manager("catalog", "--json", "--catalog", malformed), 1)
    check("malformed catalog is rejected", True)
    secret = dict(demo, token="canary-secret-value-123")
    secret_catalog = write_catalog(CATDIR / "secret.json", [secret])
    leaked = run_manager("catalog", "--json", "--catalog", secret_catalog)
    check("unknown credential-like catalog key is rejected without leakage",
          leaked.returncode == 1 and b"canary-secret-value-123" not in leaked.stdout + leaked.stderr,
          leaked.stderr)
    for bad_id in (".", ".."):
        bad = dict(demo, id=bad_id)
        path = write_catalog(CATDIR / f"dot {bad_id} catalog.json", [bad])
        ok(run_manager("catalog", "--json", "--catalog", path), 1)
    check("dot and dot-dot plugin IDs are rejected", True)
    traversal_catalog = write_catalog(CATDIR / "traversal.json", [dict(demo, manifest="../escape.json")])
    ok(run_manager("catalog", "--json", "--catalog", traversal_catalog), 1)
    check("catalog manifest traversal is rejected", True)
    offline = dict(demo, manifest="https://example.invalid/manifest.json")
    offline_catalog = write_catalog(CATDIR / "offline.json", [offline])
    ok(run_manager("catalog", "--json", "--catalog", offline_catalog), 1)
    check("network manifest location is default-denied", True)

    # ---- profiles, detection, and dry-run ---------------------------------
    dry_env = fresh_env("profiles")
    for profile in ("minimal", "recommended", "full-parity", "blood-only", "classic", "custom"):
        plan = dry_plan(dry_env, profile)
        check(f"{profile} defaults web-search off", item(plan, "web-search")["backend"] == "off"
              and item(plan, "web-search")["status"] == "off", plan["items"])
        check(f"{profile} dry-run does not auto-select curated plugins", plan["plugins"] == [], plan["plugins"])
    recommended = dry_plan(dry_env, "recommended")
    check("recommended uses measured end-to-end search plus native find/json/pick/diff",
          item(recommended, "search")["backend"] == "ripgrep"
          and item(recommended, "find")["backend"] == "native"
          and all(item(recommended, cap)["backend"] == "native" for cap in ("json", "pick", "diff")), recommended["items"])
    classic = dry_plan(dry_env, "classic")
    check("classic uses established modern executables but web remains off",
          item(classic, "find")["backend"] == "fd" and item(classic, "json")["backend"] == "jq"
          and item(classic, "pick")["backend"] == "fzf" and item(classic, "diff")["backend"] == "git"
          and item(classic, "web-search")["backend"] == "off", classic["items"])
    drop_tool("stat")
    classic_missing_stat = dry_plan(dry_env, "classic", code=1)
    check("classic requires companion stat for fd",
          item(classic_missing_stat, "find")["status"] == "missing"
          and any("stat" in issue for issue in classic_missing_stat["issues"]),
          classic_missing_stat["issues"])
    make_tool("stat", "stat (GNU coreutils) 9.12")
    blood = dry_plan(dry_env, "blood-only")
    check("blood-only notes are gate-scoped and do not claim parity",
          all(row["backend"] in ("native", "off") for row in blood["items"])
          and any("gate-scoped" in note and "no unmeasured parity" in note for note in blood["notes"]), blood["notes"])
    fallback = dry_plan(dry_env, "blood-only", sets=("search=ripgrep",))
    check("blood-only external fallback is explicit and honest",
          any("external fallback explicitly selected" in note and "parity is not claimed" in note for note in fallback["notes"]), fallback["notes"])
    custom = dry_plan(dry_env, "custom", sets=("search=ripgrep",))
    check("custom selections are independent",
          item(custom, "search")["backend"] == "ripgrep" and item(custom, "find")["backend"] == "native")
    minimal_tool = dry_plan(dry_env, "minimal", code=1, sets=("search=ripgrep",))
    check("minimal rejects tool backends as non-native",
          item(minimal_tool, "search")["status"] == "profile-denied", minimal_tool["items"])
    minimal_plugin = dry_plan(dry_env, "minimal", code=1, plugins=("echo@1.0.0",))
    check("minimal rejects optional plugins",
          minimal_plugin["plugins"][0]["status"] == "profile-denied", minimal_plugin["plugins"])
    alias_tool = ok(run_manager("install", "--dry-run", "--json", "--profile", "custom",
                                "--tool", "find=native", "--feature", "search=ripgrep", env=dry_env))
    alias_plan = json.loads(alias_tool.stdout)
    check("non-interactive --tool and --feature selectors",
          item(alias_plan, "find")["backend"] == "native"
          and item(alias_plan, "search")["backend"] == "ripgrep", alias_plan["items"])
    unknown = dry_plan(dry_env, "custom", code=1, sets=("unknown=native",))
    check("unknown --set capability is an issue",
          any("unknown capability" in issue for issue in unknown["issues"]), unknown["issues"])
    unknown_backend = dry_plan(dry_env, "custom", code=1, sets=("search=bogus",))
    check("unknown backend remains an issue", not unknown_backend["ok"])
    denied_web = dry_plan(dry_env, "custom", code=1, sets=("web-search=curl",))
    check("custom curl is gated without trusted configuration",
          item(denied_web, "web-search")["status"] == "gated", denied_web["items"])
    check("dry-run writes no installer or extension state",
          not config_path(dry_env).exists() and not lock_path(dry_env).exists())

    drop_tool("fd")
    check("recommended does not depend on fd",
          ok(install(dry_env, "recommended", dry_run=True)).returncode == 0)
    drop_tool("rg")
    recommended_missing = dry_plan(dry_env, "recommended", code=1)
    classic_missing = dry_plan(dry_env, "classic", code=1)
    check("recommended and classic report missing selected ripgrep",
          item(recommended_missing, "search")["status"] == "missing"
          and item(classic_missing, "search")["status"] == "missing")
    make_tool("fd", "fd 10.5.2")
    make_tool("rg", "ripgrep 13.0.0")
    mismatch = dry_plan(dry_env, "custom", code=1, sets=("search=ripgrep",))
    check("doctor-plan detection reports version mismatch",
          item(mismatch, "search")["status"] == "version-mismatch", mismatch["items"])
    make_tool("rg", "ripgrep 14.1.0")

    # ---- minimal apply, private config, idempotence, unattended ------------
    minimal_env = fresh_env("minimal apply")
    ok(install(minimal_env, "minimal"))
    config_file = config_path(minimal_env)
    minimal_config = read_config(minimal_env)
    check("minimal config is private and formatted for runtime handoff",
          stat.S_IMODE(config_file.stat().st_mode) == 0o600
          and minimal_config["format_version"] == 1
          and minimal_config["profile"] == "minimal"
          and minimal_config["plugins"] == []
          and selections_map(minimal_config)["find"] == "native", minimal_config)
    before = (config_file.stat().st_ino, config_file.read_bytes())
    ok(install(minimal_env, "minimal"))
    after = (config_file.stat().st_ino, config_file.read_bytes())
    check("identical reinstall preserves config inode and bytes", before == after)
    declined = ok(run_manager("install", "--json", "--profile", "classic", env=minimal_env, stdin=b""), 1)
    check("unattended EOF declines without --yes", b"aborted" in declined.stderr)
    refused = ok(run_manager("install", "--json", "--profile", "classic", env=minimal_env, stdin=b"n\n"), 1)
    check("interactive decline preserves previous config", read_config(minimal_env)["profile"] == "minimal")
    accepted = ok(run_manager("install", "--json", "--profile", "classic", env=minimal_env, stdin=b"y\n"))
    check("interactive acceptance applies", json.loads(accepted.stdout)["ok"] is True
          and read_config(minimal_env)["profile"] == "classic")

    # ---- real curated install, discover, call, and idempotence -------------
    plugin_env = fresh_env("curated plugins")
    installed_plan = plan_of(install(plugin_env, "custom", plugins=("echo@1.0.0", "web-search@1.0.0")))
    check("curated multi-plugin install succeeds from a foreign cwd", installed_plan["ok"] is True)
    for pid in ("echo", "web-search"):
        row = lock_row(plugin_env, pid)
        source_manifest = CURATED / f"plugins/{pid}/1.0.0/manifest.json"
        manifest_row = json.loads(source_manifest.read_text())
        installed_manifest = extension_root(plugin_env) / pid / "1.0.0" / "manifest.json"
        installed_entry = extension_root(plugin_env) / pid / "1.0.0" / manifest_row["entry_point"]
        check(f"{pid} is enabled, trusted, and locked with exact bytes",
              row is not None and row["enabled"] is True and row["trusted"] is True
              and installed_manifest.read_bytes() == source_manifest.read_bytes()
              and installed_entry.read_bytes() == (CURATED / f"plugins/{pid}/1.0.0/bin/harness-{pid}").read_bytes()
              and stat.S_IMODE(installed_manifest.stat().st_mode) == 0o600
              and stat.S_IMODE(installed_entry.stat().st_mode) == 0o700, row)
    check("installer stores no inert artifact.bin tree",
          not (Path(plugin_env["XDG_CONFIG_HOME"]) / "harness" / "installer" / "plugins").exists())
    discovered = ok(run_core("extension", "discover", "--json", env=plugin_env))
    check("curated plugins are discoverable through the core hop",
          {row["manifest"]["id"] for row in json.loads(discovered.stdout)["extensions"]} == {"echo", "web-search"})
    echoed = ok(run_core("extension", "call", "echo", "echo", "echo", "hello from installer", "--json", env=plugin_env))
    check("curated echo sidecar is callable end to end",
          json.loads(echoed.stdout)["payload"] == "hello from installer" and json.loads(echoed.stdout)["ok"] is True,
          echoed.stdout)
    fake_request = compact({"query": "hello", "limit": 2, "backend": "fake"}).decode()
    denied_call = ok(run_core("extension", "call", "web-search", "web-search", "search", fake_request, "--json", env=plugin_env), 3)
    check("web-search call still requires explicit approval", b"permission denied" in denied_call.stderr)
    fake_call = ok(run_core("extension", "call", "web-search", "web-search", "search", fake_request, "--json", "--yes", env=plugin_env))
    check("curated web-search sidecar handshakes and calls without network",
          json.loads(fake_call.stdout)["ok"] is True
          and json.loads(json.loads(fake_call.stdout)["payload"]) == fake_response(2), fake_call.stdout)
    tracked = [config_path(plugin_env), lock_path(plugin_env)]
    for pid in ("echo", "web-search"):
        manifest_row = json.loads((CURATED / f"plugins/{pid}/1.0.0/manifest.json").read_text())
        tracked.extend([extension_root(plugin_env) / pid / "1.0.0" / "manifest.json",
                        extension_root(plugin_env) / pid / "1.0.0" / manifest_row["entry_point"]])
    before = [(path.stat().st_ino, path.read_bytes()) for path in tracked]
    reinstall = ok(install(plugin_env, "custom", plugins=("echo@1.0.0", "web-search@1.0.0")))
    check("identical curated reinstall reports already-installed",
          all(row["status"] == "already-installed" for row in json.loads(reinstall.stdout)["plugins"]), reinstall.stdout)
    after = [(path.stat().st_ino, path.read_bytes()) for path in tracked]
    check("identical curated reinstall preserves every inode and byte", before == after)

    echo_v2 = make_plugin("echo", "2.0.0", b"version-two\n")
    before = state_bytes(plugin_env)
    rejected = install_plugin_plan(plugin_env, echo_v2, "update.json", "echo@2.0.0", code=1)
    check("installer explicitly rejects updates rather than claiming rollback",
          rejected["plugins"][0]["status"] == "update-rejected"
          and before == state_bytes(plugin_env), rejected["plugins"])
    echo_conflict = make_plugin("echo", "1.0.0", b"conflicting-content\n")
    rejected = install_plugin_plan(plugin_env, echo_conflict, "conflict.json", "echo@1.0.0", code=1)
    check("same-version different content remains immutable",
          rejected["plugins"][0]["status"] in ("immutable-conflict", "installed-manifest-mismatch")
          and before == state_bytes(plugin_env), rejected["plugins"])

    # ---- doctor aggregates installer and real extension health -------------
    report = plan_of(run_core("doctor", "--json", env=plugin_env))
    check("top-level doctor aggregates healthy installer and extension state",
          report["ok"] is True and report["config_present"] is True and report["issues"] == []
          and report["extension_issues"] == [], report)
    echo_manifest_row = json.loads((CURATED / "plugins/echo/1.0.0/manifest.json").read_text())
    echo_entry = extension_root(plugin_env) / "echo/1.0.0" / echo_manifest_row["entry_point"]
    original_entry = echo_entry.read_bytes()
    echo_entry.write_bytes(b"tampered")
    before = state_bytes(plugin_env)
    report = plan_of(run_core("doctor", "--json", env=plugin_env), 1)
    check("doctor reports entry hash damage without repairing it",
          report["extension_issues"] and any("SHA-256" in issue for issue in report["issues"])
          and echo_entry.read_bytes() == b"tampered"
          and before == state_bytes(plugin_env), report)
    echo_entry.write_bytes(original_entry)
    echo_manifest = extension_root(plugin_env) / "echo/1.0.0/manifest.json"
    original_manifest = echo_manifest.read_bytes()
    echo_manifest.chmod(0o644)
    doctor_check("doctor reports installed manifest permission tamper once without changing it", plugin_env,
                 lambda result, report: sum("0600" in issue for issue in report["issues"]) == 1
                 and not any("no verified installer manifest pin" in note for note in report["notes"])
                 and stat.S_IMODE(echo_manifest.stat().st_mode) == 0o644)
    echo_manifest.chmod(0o600)
    echo_manifest.write_bytes(b"{}\n")
    doctor_check("doctor reports exact installed manifest byte tamper", plugin_env,
                 lambda result, report: any("manifest" in issue for issue in report["issues"]))
    echo_manifest.write_bytes(original_manifest)
    ok(run_manager("doctor", "--json", env=plugin_env))

    tool_env = fresh_env("doctor tools")
    ok(install(tool_env, "classic"))
    drop_tool("rg")
    doctor_check("doctor reports a missing selected tool", tool_env,
                 lambda result, report: any("rg" in issue and "missing" in issue for issue in report["issues"]))
    make_tool("rg", "ripgrep 13.0.0")
    doctor_check("doctor reports selected tool version mismatch", tool_env,
                 lambda result, report: any("requires >= 14.0.0" in issue for issue in report["issues"]))
    make_tool("rg", "ripgrep 14.1.0")
    config_path(tool_env).chmod(0o644)
    doctor_check("doctor reports non-private config mode", tool_env,
                 lambda result, report: any("0600" in issue for issue in report["issues"]))
    config_path(tool_env).chmod(0o600)
    fresh = fresh_env("fresh doctor")
    report = plan_of(run_manager("doctor", "--json", env=fresh))
    check("fresh doctor is read-only and reports no config",
          report["ok"] is True and report["config_present"] is False and report["notes"]
          and not config_path(fresh).exists() and not lock_path(fresh).exists(), report)

    # ---- explicit Custom web-search gate and configured loopback -----------
    web_denied_env = fresh_env("web denied")
    auth = ROOT / "auth header with spaces"
    auth.write_text("Authorization: Bearer installer-loopback-canary\n")
    auth.chmod(0o600)
    base_only = dict(web_denied_env, HARNESS_WEB_SEARCH_BASE_URL="http://127.0.0.1:9")
    auth_only = dict(web_denied_env, HARNESS_WEB_SEARCH_AUTH_FILE=str(auth))
    bad_mode = dict(web_denied_env, HARNESS_WEB_SEARCH_BASE_URL="http://127.0.0.1:9",
                    HARNESS_WEB_SEARCH_AUTH_FILE=str(auth))
    auth.chmod(0o644)
    for label, env in (("missing both", web_denied_env), ("base only", base_only), ("auth only", auth_only), ("bad auth mode", bad_mode)):
        result = dry_plan(env, "custom", code=1, sets=("web-search=curl",))
        check(f"web-search remains gated: {label}", item(result, "web-search")["status"] == "gated", result["items"])
    auth.chmod(0o600)

    server = WebServer()
    server.reset(body=compact(fake_response(2)))
    web_env = fresh_env("web configured")
    web_env.update(HARNESS_WEB_SEARCH_BASE_URL=server.url,
                   HARNESS_WEB_SEARCH_AUTH_FILE=str(auth),
                   HARNESS_WEB_SEARCH_TIMEOUT_MS="2000")
    try:
        non_custom = dry_plan(web_env, "recommended", code=1, sets=("web-search=curl",))
        check("valid configuration does not enable web-search outside Custom",
              item(non_custom, "web-search")["status"] == "gated", non_custom["items"])
        configured = ok(install(web_env, "custom", plugins=("web-search@1.0.0",), sets=("web-search=curl",)))
        plan = json.loads(configured.stdout)
        check("explicit Custom curl succeeds with trusted loopback configuration",
              plan["ok"] is True and item(plan, "web-search")["backend"] == "curl"
              and item(plan, "web-search")["status"] == "ok", plan["items"])
        check("installer makes no provider request and records no endpoint or auth material",
              not server.records and selections_map(read_config(web_env))["web-search"] == "curl"
              and server.url not in config_path(web_env).read_text()
              and str(auth) not in config_path(web_env).read_text()
              and b"installer-loopback-canary" not in config_path(web_env).read_bytes() + configured.stdout + configured.stderr)
        unconfigured_doctor = dict(web_env)
        unconfigured_doctor.pop("HARNESS_WEB_SEARCH_BASE_URL")
        unconfigured_doctor.pop("HARNESS_WEB_SEARCH_AUTH_FILE")
        ok(run_manager("doctor", "--json", env=unconfigured_doctor), 1)
        check("doctor rechecks web configuration instead of trusting recorded curl", True)
        ok(run_manager("doctor", "--json", env=web_env))
        curl_request = compact({"query": "hello", "limit": 2, "backend": "curl"}).decode()
        called = ok(run_core("extension", "call", "web-search", "web-search", "search", curl_request,
                             "--json", "--yes", env=web_env))
        server.wait_request()
        record = server.records[-1]
        check("configured loopback curl call succeeds with canonical request and auth",
              json.loads(called.stdout)["ok"] is True
              and json.loads(json.loads(called.stdout)["payload"]) == fake_response(2)
              and record["path"] == "/search" and json.loads(record["body"]) == {"query": "hello", "limit": 2, "backend": "curl"}
              and record["authorization"] == "Bearer installer-loopback-canary")
        check("loopback auth value never leaks to CLI output or recorded state",
              b"installer-loopback-canary" not in called.stdout + called.stderr
              + config_path(web_env).read_bytes() + lock_path(web_env).read_bytes())
    finally:
        server.close()

    # Auth metadata is checked again after the interactive plan.
    auth_tamper_env = fresh_env("web auth apply tamper")
    auth_tamper_env.update(HARNESS_WEB_SEARCH_BASE_URL="http://127.0.0.1:9",
                           HARNESS_WEB_SEARCH_AUTH_FILE=str(auth))
    process, prefix = start_interactive(auth_tamper_env, fixture, None, ("web-search=curl",))
    auth.chmod(0o644)
    try:
        result = finish_interactive(process, prefix)
    finally:
        auth.chmod(0o600)
        if process.poll() is None:
            process.kill()
            process.communicate()
    check("apply rechecks auth mode after planning",
          result.returncode == 1 and not config_path(auth_tamper_env).exists(), result.stderr)

    # ---- bad pins, project trust, and no lifecycle execution ---------------
    bad_env = fresh_env("bad pins")
    bad_artifact = make_plugin("badartifact", "1.0.0", b"bad\n", sha_override="0" * 64)
    result = install_plugin_plan(bad_env, bad_artifact, "bad artifact.json", "badartifact@1.0.0", code=1)
    check("bad artifact hash is rejected before installation",
          result["plugins"][0]["status"] == "hash-mismatch" and lock_row(bad_env, "badartifact") is None
          and not config_path(bad_env).exists(), result["plugins"])
    bad_manifest = make_plugin("badmanifest", "1.0.0", b"bad-manifest\n", manifest_sha_override="0" * 64)
    result = install_plugin_plan(bad_env, bad_manifest, "bad manifest.json", "badmanifest@1.0.0", code=1)
    check("bad manifest hash is independently rejected",
          result["plugins"][0]["status"] == "manifest-hash-mismatch" and lock_row(bad_env, "badmanifest") is None,
          result["plugins"])
    semantic = make_plugin("semantic", "1.0.0", b"semantic\n", manifest_updates={"sha256": "0" * 64})
    result = install_plugin_plan(bad_env, semantic, "semantic.json", "semantic@1.0.0", code=1)
    check("manifest entry pin must match the catalog artifact pin",
          result["plugins"][0]["status"] == "manifest-mismatch" and lock_row(bad_env, "semantic") is None,
          result["plugins"])

    project_env = fresh_env("project trust")
    project = make_plugin("project", "1.0.0", b"project\n", project=True)
    project_catalog = write_catalog(CATDIR / "project.json", [project])
    result = plan_of(install(project_env, "custom", project_catalog, ("project@1.0.0",)), 1)
    check("project plugin requires explicit trust",
          result["plugins"][0]["status"] == "untrusted" and lock_row(project_env, "project") is None)
    ok(install(project_env, "custom", project_catalog, ("project@1.0.0",), extra=("--trust-project",)))
    check("trusted project plugin is enabled and trusted in the real lock",
          lock_row(project_env, "project")["trusted"] is True and lock_row(project_env, "project")["enabled"] is True)

    lifecycle_env = fresh_env("lifecycle")
    marker = ROOT / "lifecycle-marker"
    script = make_plugin("scripty", "1.0.0", f"#!/bin/sh\ntouch '{marker}'\n".encode())
    script_catalog = write_catalog(CATDIR / "scripty.json", [script])
    ok(install(lifecycle_env, "custom", script_catalog, ("scripty@1.0.0",)))
    check("installation never executes artifact lifecycle scripts", not marker.exists())

    # ---- genuine multi-plugin and config-commit rollback -------------------
    rollback_env = fresh_env("multi rollback")
    ok(install(rollback_env, "minimal"))
    baseline_config = config_path(rollback_env).read_bytes()
    baseline_lock = write_empty_lock(rollback_env)
    first = make_plugin("first", "1.0.0", b"first\n")
    second = make_plugin("second", "1.0.0", b"second\n")
    rollback_catalog = write_catalog(CATDIR / "rollback.json", [first, second])
    blocker = extension_root(rollback_env) / "second"
    blocker.mkdir(parents=True)
    sentinel = blocker / "sentinel"
    sentinel.write_bytes(b"preexisting-unlocked-data")
    result = ok(install(rollback_env, "custom", rollback_catalog, ("first@1.0.0", "second@1.0.0")), 1)
    check("partial multi-plugin apply fails and rolls back the first plugin",
          result.returncode == 1 and lock_row(rollback_env, "first") is None
          and not (extension_root(rollback_env) / "first").exists()
          and sentinel.read_bytes() == b"preexisting-unlocked-data"
          and config_path(rollback_env).read_bytes() == baseline_config
          and lock_path(rollback_env).read_bytes() == baseline_lock, result.stderr)

    commit_env = fresh_env("commit rollback")
    ok(install(commit_env, "minimal"))
    baseline_config = config_path(commit_env).read_bytes()
    check("commit rollback starts without an extension lock", not lock_path(commit_env).exists())
    installer_dir = config_path(commit_env).parent
    saved_mode = stat.S_IMODE(installer_dir.stat().st_mode)
    installer_dir.chmod(0o500)
    try:
        result = ok(install(commit_env, "custom", plugins=("echo@1.0.0",)), 1)
        check("config commit failure rolls back a completed plugin install",
              lock_row(commit_env, "echo") is None
              and not (extension_root(commit_env) / "echo").exists()
              and config_path(commit_env).read_bytes() == baseline_config
              and not lock_path(commit_env).exists(), result.stderr)
    finally:
        installer_dir.chmod(saved_mode)

    # ---- deterministic post-plan pathname and permission tamper ------------
    def manifest_only(row):
        path = manifest_path(row)
        value = json.loads(path.read_text())
        value["capabilities"] = ["echo", "web-search"]
        value["permissions"] = ["network"]
        path.write_text(json.dumps(value, separators=(",", ":")) + "\n")

    def artifact_only(row):
        artifact_path(row).write_bytes(b"replacement-entry\n")

    def both(row):
        manifest_only(row)
        artifact_only(row)

    def manifest_mode(row):
        manifest_path(row).chmod(0o666)

    tamper_case("manifest capability swap", manifest_only)
    tamper_case("artifact replacement", artifact_only)
    tamper_case("manifest and artifact replacement", both)
    tamper_case("manifest permission replacement", manifest_mode)

    # ---- config secret rejection ------------------------------------------
    secret_env = fresh_env("config secret")
    secret_row = write_config(secret_env, "minimal", [("search", "native")])
    secret_row["api_key"] = "config-canary-secret"
    write_config_bytes(secret_env, json.dumps(secret_row).encode())
    result = run_manager("doctor", "--json", env=secret_env)
    check("unknown config credential key is rejected without value leakage",
          result.returncode == 1 and b"config-canary-secret" not in result.stdout + result.stderr,
          result.stderr)

    # ---- core hop, non-collision, and manager defaulting routes ------------
    hop_env = fresh_env("hop consistency")
    for argv in (("catalog", "--json"), ("doctor", "--json"), ("extension",),
                 ("install", "--dry-run", "--json", "--profile", "minimal")):
        core = run_core(*argv, env=hop_env)
        direct = run_manager(*argv, env=hop_env)
        check(f"top-level hop matches direct manager: {' '.join(argv)}",
              outcome(core) == outcome(direct),
              {"core": outcome(core), "direct": outcome(direct)})
    unknown_core = run_core("install", "--dry-run", "--json", "--profile", "custom", "--set", "unknown=native", env=hop_env)
    check("unknown capability through core hop reaches installer, not extension prepend",
          unknown_core.returncode == 1 and b"unknown capability" in unknown_core.stdout
          and b"usage: harness extension" not in unknown_core.stderr, unknown_core.stderr)

    extension_env = fresh_env("extension noncollision")
    hop_plugin = make_plugin("hop", "1.0.0", (CURATED / "plugins/echo/1.0.0/bin/harness-echo").read_bytes())
    ok(run_core("extension", "install", manifest_path(hop_plugin), artifact_path(hop_plugin), "--json", env=extension_env))
    check("extension install through core hop does not collide with installer install",
          lock_row(extension_env, "hop") is not None)
    core_doctor = run_core("extension", "doctor", "--json", env=extension_env)
    direct_doctor = run_manager("extension", "doctor", "--json", env=extension_env)
    check("extension doctor through core hop matches direct explicit route",
          outcome(core_doctor) == outcome(direct_doctor)
          and core_doctor.returncode == 0, core_doctor.stderr)

    # Direct extension installation must confine both identity components.
    # Sentinels occupy the exact paths that dot/dot-dot used to reach.
    for pid, version in ((".", "1.0.0"), ("..", "1.0.0"), ("escape", "."), ("escape", "..")):
        traversal_env = fresh_env(f"direct traversal {pid} {version}")
        row = make_plugin(pid, version, (CURATED / "plugins/echo/1.0.0/bin/harness-echo").read_bytes())
        entry_target = (extension_root(traversal_env) / pid / version / "bin/plugin binary").resolve()
        manifest_target = (extension_root(traversal_env) / pid / version / "manifest.json").resolve()
        entry_target.parent.mkdir(parents=True, exist_ok=True)
        entry_target.write_bytes(b"entry-sentinel")
        manifest_target.write_bytes(b"manifest-sentinel")
        rejected = run_core("extension", "install", manifest_path(row), artifact_path(row), "--json", env=traversal_env)
        removed = run_core("extension", "remove", pid, "--json", env=traversal_env)
        check(f"direct extension identity is confined: {pid}@{version}",
              rejected.returncode == 1 and removed.returncode == 1
              and entry_target.read_bytes() == b"entry-sentinel"
              and manifest_target.read_bytes() == b"manifest-sentinel"
              and read_lock(traversal_env)["extensions"] == [],
              {"install": outcome(rejected), "remove": outcome(removed)})

    route_env = fresh_env("all default routes")
    capabilities = ("search", "find", "json", "pick", "diff")
    write_config(route_env, "custom", [(cap, "off") for cap in capabilities])
    for capability in capabilities:
        core = run_core(capability, "--json", env=route_env)
        direct = run_manager(capability, "--json", env=route_env)
        check(f"manager defaulting route reaches {capability} CLI error path",
              core.returncode == 3 and direct.returncode == 3
              and b"disabled by the installer profile" in core.stderr
              and outcome(core) == outcome(direct),
              {"core": outcome(core), "direct": outcome(direct)})
        bare_core = run_core(capability, env=route_env)
        bare_direct = run_manager(capability, env=route_env)
        check(f"bare configured {capability} reaches the manager instead of silent usage exit",
              bare_core.returncode == 3 and bare_direct.returncode == 3
              and b"disabled by the installer profile" in bare_core.stderr
              and outcome(bare_core) == outcome(bare_direct),
              {"core": outcome(bare_core), "direct": outcome(bare_direct)})

    delegate_env = fresh_env("default handoff")
    write_config(delegate_env, "custom", [("search", "native")])
    workspace = ROOT / "workspace with spaces"
    workspace.mkdir()
    (workspace / "a.txt").write_text("foo\n")
    marker = ROOT / "delegate args with spaces"
    delegate = write_stub(
        ROOT, "delegate stub with spaces",
        "printf '%s\\n' \"$@\" > \"$HARNESS_STUB_MARKER\"\n"
        "printf '%s\\n' '{\"matches\":[],\"truncated\":false}'\n")
    delegate_env.update(HARNESS_NATIVE=str(delegate), HARNESS_STUB_MARKER=str(marker))
    base_args = ("search", "--workspace", workspace, "--pattern", "foo", "--yes", "--json")
    injected = ok(run_core(*base_args, env=delegate_env))
    lines = marker.read_text().splitlines()
    check("configured core hop injects recorded search backend",
          json.loads(injected.stdout) == {"matches": [], "truncated": False}
          and lines.count("--backend") == 1 and lines[lines.index("--backend") + 1] == "native", lines)
    write_config(delegate_env, "custom", [("search", "ripgrep")])
    explicit = ok(run_core(*base_args, "--backend", "native", env=delegate_env))
    lines = marker.read_text().splitlines()
    check("explicit --backend is preserved without a second injected value",
          json.loads(explicit.stdout) == {"matches": [], "truncated": False}
          and lines.count("--backend") == 1 and "ripgrep" not in lines
          and lines[lines.index("--backend") + 1] == "native", lines)
    marker.write_text("")
    equals = run_core(*base_args, "--backend=native", env=delegate_env)
    lines = marker.read_text().splitlines()
    check("explicit --backend=value is preserved without a second injected value",
          equals.returncode == 0 and json.loads(equals.stdout) == {"matches": [], "truncated": False}
          and lines.count("--backend=native") == 1 and "--backend" not in lines and "ripgrep" not in lines,
          {"result": outcome(equals), "args": lines})

    # Recursion fails closed through direct and wrapper manager paths. Real
    # manager paths with spaces or equals work through direct envp spawning.
    delegated_manager_env = dict(hop_env, HARNESS_MANAGER_DELEGATING="1")
    direct_manager = run_manager("--harness-internal-manager-delegate", "catalog", "--json", env=delegated_manager_env)
    check("manager accepts a legitimate hop only with both delegation markers",
          direct_manager.returncode == 0 and json.loads(direct_manager.stdout) == catalog,
          outcome(direct_manager))
    inherited_only = run_manager("catalog", "--json", env=delegated_manager_env)
    flag_only = run_manager("--harness-internal-manager-delegate", "catalog", "--json", env=hop_env)
    core_inherited = run_core("--version", env=delegated_manager_env)
    core_flag = run_core("--harness-internal-manager-delegate", "catalog", "--json", env=hop_env)
    check("inherited-only and flag-only manager recursion markers fail closed",
          inherited_only.returncode == 2 and flag_only.returncode == 2
          and core_inherited.returncode == 2 and core_flag.returncode == 2
          and b"recursive manager delegate refused" in inherited_only.stderr
          and b"recursive manager delegate refused" in flag_only.stderr
          and b"recursive manager delegate refused" in core_inherited.stderr
          and b"recursive manager delegate refused" in core_flag.stderr,
          {"inherited": [inherited_only.returncode, inherited_only.stderr],
           "flag": [flag_only.returncode, flag_only.stderr],
           "core": [core_inherited.returncode, core_inherited.stderr],
           "core_flag": [core_flag.returncode, core_flag.stderr]})
    for label, manager_override, extra in (
        ("self", BIN, {}),
        ("indirect wrapper", ROOT / "manager wrapper core", {"HARNESS_REAL_CORE": BIN}),
    ):
        recursive_env = dict(hop_env, HARNESS_MANAGER=str(manager_override), **extra)
        if label == "indirect wrapper":
            write_stub(manager_override.parent, manager_override.name,
                       "exec \"$HARNESS_REAL_CORE\" \"$@\"\n")
        recursive = run_core("catalog", "--json", env=recursive_env)
        check(f"manager recursion is refused through {label}",
              recursive.returncode == 2
              and recursive.stderr.count(b"recursive manager delegate refused") == 1,
              outcome(recursive))
    manager_copy = make_manager_copy("harness-manager valid")
    copied = run_core("extension", "discover", "--json",
                      env=dict(hop_env, HARNESS_MANAGER=str(manager_copy)))
    check("valid manager path containing spaces preserves argument forwarding",
          copied.returncode == 0 and json.loads(copied.stdout)["extensions"] == [],
          outcome(copied))
    equals_manager = make_manager_copy("harness-manager=invalid")
    equals_result = run_core("extension", "discover", "--json",
                             env=dict(hop_env, HARNESS_MANAGER=str(equals_manager)))
    check("manager path containing equals preserves argument forwarding",
          equals_result.returncode == 0 and json.loads(equals_result.stdout)["extensions"] == []
          and b"env:" not in equals_result.stderr,
          outcome(equals_result))
    relative_manager = run_core("catalog", "--json", env=dict(hop_env, HARNESS_MANAGER="relative/manager"))
    check("relative slashed HARNESS_MANAGER fails closed",
          relative_manager.returncode == 1 and b"absolute path or bare name" in relative_manager.stderr,
          outcome(relative_manager))
    bare_env = dict(hop_env, HARNESS_MANAGER="harness-manager", PATH=str(PREFIX) + ":/usr/bin:/bin")
    bare_result = run_core("catalog", "--json", env=bare_env)
    check("bare manager name retains PATH lookup",
          bare_result.returncode == 0 and json.loads(bare_result.stdout) == catalog,
          outcome(bare_result))
    truncating_manager = write_stub(
        ROOT, "truncating manager",
        "/usr/bin/dd if=/dev/zero bs=1048576 count=17 2>/dev/null\n")
    truncated = run_core("catalog", "--json", env=dict(hop_env, HARNESS_MANAGER=str(truncating_manager)))
    check("delegate output bound suppresses truncated bytes",
          truncated.returncode == 1 and truncated.stdout == b""
          and b"output exceeds the delegate limit" in truncated.stderr,
          [truncated.returncode, len(truncated.stdout), truncated.stderr])

    # The runtime selection reader and manager/doctor decoder must accept and
    # reject the same complete document, not merely the selected capability.
    strict_env = fresh_env("strict runtime config")
    strict_base = write_config(strict_env, "custom", [("search", "native")])
    strict_valid_doctor = run_manager("doctor", "--json", env=strict_env)
    strict_valid_core = run_core("search", env=strict_env)
    strict_valid_direct = run_manager("search", env=strict_env)
    check("strict runtime config accepts the same valid document as doctor",
          strict_valid_doctor.returncode == 0 and strict_valid_core.returncode == 2
          and b"usage: harness search" in strict_valid_core.stderr
          and outcome(strict_valid_core) == outcome(strict_valid_direct),
          [strict_valid_doctor.returncode, strict_valid_core.returncode, strict_valid_core.stderr])
    valid_pin = {"id": "echo", "version": "1.0.0", "sha256": "a" * 64, "manifest_sha256": "b" * 64}
    strict_cases = []

    def strict_case(label, mutate):
        row = json.loads(json.dumps(strict_base))
        mutate(row)
        strict_cases.append((label, json.dumps(row, separators=(",", ":")).encode()))

    strict_case("unknown root field", lambda row: row.update(extra=True))
    strict_case("unknown selection field", lambda row: row["selections"][0].update(extra=True))
    strict_case("unknown plugin field", lambda row: row.update(plugins=[dict(valid_pin, extra=True)]))
    strict_case("duplicate capability", lambda row: row.update(selections=row["selections"] * 2))
    strict_case("duplicate plugin", lambda row: row.update(plugins=[valid_pin, dict(valid_pin, version="2.0.0")]))
    strict_case("dot plugin id", lambda row: row.update(plugins=[dict(valid_pin, id="..")]))
    strict_case("dot plugin version", lambda row: row.update(plugins=[dict(valid_pin, version=".")]))
    strict_case("invalid plugin hash", lambda row: row.update(plugins=[dict(valid_pin, manifest_sha256="A" * 64)]))
    strict_case("invalid profile", lambda row: row.update(profile="everything"))
    strict_case("wrong format version", lambda row: row.update(format_version=2))
    strict_case("non-string selection", lambda row: row["selections"][0].update(backend=1))
    strict_case("missing plugin pin", lambda row: row.update(plugins=[{k: v for k, v in valid_pin.items() if k != "manifest_sha256"}]))
    for field, label in (("profile", "missing profile"), ("format_version", "missing format version"),
                         ("selections", "missing selections"), ("plugins", "missing plugins")):
        strict_case(label, lambda row, field=field: row.pop(field))
    strict_case("string format version", lambda row: row.update(format_version="1"))
    strict_case("float format version", lambda row: row.update(format_version=1.0))
    strict_case("null format version", lambda row: row.update(format_version=None))
    strict_case("null backend", lambda row: row["selections"][0].update(backend=None))
    strict_case("unknown capability", lambda row: row["selections"].append({"capability": "serach", "backend": "native"}))
    strict_case("unknown runtime backend", lambda row: row["selections"][0].update(backend="rg-fast"))
    strict_case("minimal tool backend", lambda row: row.update(profile="minimal", selections=[{"capability": "search", "backend": "ripgrep"}]))
    strict_case("minimal optional plugin", lambda row: row.update(profile="minimal", plugins=[valid_pin]))
    encoded_base = json.dumps(strict_base, separators=(",", ":")).encode()
    strict_cases.append(("trailing JSON value", encoded_base + b"{}"))
    strict_cases.append(("duplicate root field", encoded_base.replace(b'{"format_version":1', b'{"format_version":1,"format_version":1', 1)))
    strict_cases.append(("invalid UTF-8", encoded_base.replace(b'"native"', b'"native\xff"', 1)))
    oversized = json.loads(json.dumps(strict_base))
    oversized["plugins"] = [dict(valid_pin, id=f"plugin-{index}") for index in range(2000)]
    strict_cases.append(("oversized config", json.dumps(oversized, separators=(",", ":")).encode()))
    for label, raw in strict_cases:
        write_config_bytes(strict_env, raw)
        doctor = run_manager("doctor", "--json", env=strict_env)
        core = run_core("search", env=strict_env)
        direct = run_manager("search", env=strict_env)
        check(f"runtime and doctor reject identical strict-config case: {label}",
              doctor.returncode == 1 and core.returncode == 1
              and b"installer defaults are invalid" in core.stderr
              and outcome(core) == outcome(direct),
              {"doctor": outcome(doctor), "core": outcome(core), "direct": outcome(direct)})

    off_apply_env = fresh_env("installed off capability")
    ok(install(off_apply_env, "custom", sets=("search=off",)))
    check("installer apply records an explicit off selection",
          selections_map(read_config(off_apply_env))["search"] == "off"
          and run_core("search", env=off_apply_env).returncode == 3
          and run_manager("doctor", "--json", env=off_apply_env).returncode == 0)
    off_env = fresh_env("explicit off capability")
    write_config(off_env, "custom", [("search", "off")])
    off_doctor = run_manager("doctor", "--json", env=off_env)
    off_core = run_core("search", env=off_env)
    off_direct = run_manager("search", env=off_env)
    check("explicit off is schema-valid and consistently disabled",
          off_doctor.returncode == 0 and off_core.returncode == 3 and off_direct.returncode == 3
          and outcome(off_core) == outcome(off_direct),
          {"doctor": outcome(off_doctor), "core": outcome(off_core)})
    write_config(off_env, "custom", [("search", "native")])
    config_path(off_env).chmod(0o644)
    insecure_core = run_core("search", env=off_env)
    insecure_doctor = run_manager("doctor", "--json", env=off_env)
    check("non-private config fails closed at runtime and is reported by doctor",
          insecure_core.returncode == 1 and b"installer defaults are invalid" in insecure_core.stderr
          and insecure_doctor.returncode == 1,
          [insecure_core.returncode, insecure_core.stderr, insecure_doctor.returncode])

    custom_caps = json.loads(json.dumps(CAPS))
    custom_caps[0]["backends"].append({"id": "rg-fast", "kind": "native", "tool": "", "min_version": ""})
    custom_catalog = write_catalog(CATDIR / "unsupported runtime catalog.json", [], custom_caps)
    custom_env = fresh_env("unsupported runtime backend")
    write_config(custom_env, "custom", [("search", "rg-fast")])
    custom_plan = install(custom_env, "custom", custom_catalog, sets=("search=rg-fast",), dry_run=True)
    custom_doctor = run_manager("doctor", "--json", "--catalog", custom_catalog, env=custom_env)
    custom_core = run_core("search", env=custom_env)
    check("custom catalogs cannot expand the runtime backend allowlist",
          custom_plan.returncode == 1 and custom_doctor.returncode == 1 and custom_core.returncode == 1
          and b"not supported by the runtime" in custom_plan.stdout
          and b"not supported by the runtime" in custom_doctor.stdout
          and b"installer defaults are invalid" in custom_core.stderr,
          {"plan": outcome(custom_plan), "doctor": outcome(custom_doctor),
           "core": outcome(custom_core)})

    kind_caps = json.loads(json.dumps(CAPS))
    kind_backend = next(row for row in kind_caps[0]["backends"] if row["id"] == "ripgrep")
    kind_backend.update(kind="native", tool="")
    kind_catalog = write_catalog(CATDIR / "misclassified runtime catalog.json", [], kind_caps)
    kind_env = fresh_env("misclassified runtime backend")
    write_config(kind_env, "minimal", [("search", "ripgrep")])
    kind_config_before = config_path(kind_env).read_bytes()
    kind_plan = install(kind_env, "minimal", kind_catalog, sets=("search=ripgrep",), dry_run=True)
    kind_doctor = run_manager("doctor", "--json", "--catalog", kind_catalog, env=kind_env)
    kind_core = run_core("search", env=kind_env)
    check("catalog backend kind cannot drift from runtime classification",
          kind_plan.returncode == 1 and kind_doctor.returncode == 1 and kind_core.returncode == 1
          and b"installer defaults are invalid" in kind_core.stderr
          and config_path(kind_env).read_bytes() == kind_config_before,
          {"plan": outcome(kind_plan), "doctor": outcome(kind_doctor),
           "core": outcome(kind_core)})

    # Doctor compares config pins with the selected catalog and inspects every
    # locked manifest, including plugins installed directly without a config.
    plugin_config = read_config(plugin_env)
    echo_pin = next(row for row in plugin_config["plugins"] if row["id"] == "echo")
    echo_pin["manifest_sha256"] = "0" * 64
    write_config_bytes(plugin_env, json.dumps(plugin_config, separators=(",", ":")).encode())
    doctor_check("doctor compares installer plugin pins with the selected catalog", plugin_env,
                 lambda result, report: b"selected catalog pins" in result.stdout)
    empty_catalog = write_catalog(CATDIR / "empty plugin catalog.json", [])
    doctor_check("doctor reports config plugins absent from the selected catalog", plugin_env,
                 lambda result, report: b"absent from the selected catalog" in result.stdout,
                 extra=("--catalog", empty_catalog))

    direct_manifest = extension_root(extension_env) / "hop/1.0.0/manifest.json"
    canonical_manifest = direct_manifest.read_bytes()
    noncanonical_manifest = json.dumps(json.loads(canonical_manifest), indent=2).encode()
    direct_manifest.write_bytes(noncanonical_manifest)
    doctor_check(
        "doctor handles non-canonical lock-only manifests without fabricated byte pins", extension_env,
        lambda r, report: b"no verified installer manifest pin" in r.stdout
        and b"nothing has been installed" not in r.stdout, code=0)
    direct_manifest.write_bytes(noncanonical_manifest + b"\n")
    doctor_check("doctor inspects locked manifests that are absent from installer config",
                 extension_env, lambda r, report: b"installed manifest is invalid" in r.stdout
                 and direct_manifest.read_bytes() == noncanonical_manifest + b"\n")
    direct_manifest.write_bytes(canonical_manifest)
    direct_manifest.chmod(0o600)
    hop_entry = extension_root(extension_env) / "hop/1.0.0" / lock_row(extension_env, "hop")["manifest"]["entry_point"]
    hop_entry.chmod(0o755)
    doctor_check("doctor checks entry modes for lock-only plugins", extension_env,
                 lambda r, report: b"installed entry is not a regular 0700 file" in r.stdout)
    hop_entry.chmod(0o700)
    ok(run_manager("doctor", "--json", env=extension_env))

    evidence = {
        "ok": True,
        "checks": CHECKS,
        "artifact_boundary": "Linux x86-64 ELF only; no other platform claimed",
        "curated_plugins": {
            row["id"]: {"sha256": row["sha256"], "manifest_sha256": row["manifest_sha256"]}
            for row in catalog["plugins"]
        },
        "transaction": "Exact dual-pinned byte snapshots installed through install_extension_bytes; fresh-id reverse rollback; updates rejected; no concurrent rollback safety claimed",
    }
    save("installer-integration.json", json.dumps(evidence, indent=2).encode() + b"\n")
    print(f"ok: {len(CHECKS)} installer checks")
finally:
    TMP.cleanup()
