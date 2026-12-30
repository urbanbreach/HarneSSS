#!/usr/bin/env python3
"""Phase 7 clean-room proof: install only released artifacts and drive the workflow.

Copies the release binaries, helper adapters, and catalog into a clean temporary
room (no source tree, .git, or .blood store), runs with fresh HOME/XDG/state and
a host PATH that excludes the repository, then proves:
  install -> doctor -> coding task -> resume -> plugin install/switch/remove ->
  upgrade rejection -> failed config-commit rollback -> black-box ACP repository test driver
  -> standalone external ACP client -> every installer profile in isolated fresh rooms.

This script is evidence tooling (excluded from LOC by bench/loc.py). It cleans
its temporary room on exit; logs and summary are written under --out.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PROJECT = HERE.parents[2]
ARTIFACTS = (
    "harness",
    "harness-runtime",
    "harness-manager",
    "harness-acp",
    "harness-native",
    "harness-find",
    "harness-find-fd",
    "harness-json",
    "harness-json-jq",
    "harness-pick",
    "harness-pick-fzf",
    "harness-diff",
    "harness-web-search",
    "harness-echo",
)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sse(delta, finish=None):
    return b"data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": finish}]}, separators=(",", ":")).encode() + b"\n\n"


class ScriptedProvider(BaseHTTPRequestHandler):
    mode = "write"
    requests = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length))
        ScriptedProvider.requests.append(body)
        messages = body.get("messages", [])
        latest = max((i for i, row in enumerate(messages) if row.get("role") == "user"), default=-1)
        has_tool = latest >= 0 and any(row.get("role") == "tool" for row in messages[latest + 1:])
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if ScriptedProvider.mode == "write":
            if has_tool:
                payload = sse({"content": "Done"}, "stop") + b"data: [DONE]\n\n"
            else:
                args = json.dumps({"path": "clean-room.txt", "content": "written by clean-room\n"}, separators=(",", ":"))
                payload = sse({"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {"name": "write_file", "arguments": args}}]}, "tool_calls") + b"data: [DONE]\n\n"
        else:
            payload = sse({"content": "Resumed"}, "stop") + b"data: [DONE]\n\n"
        try:
            self.wfile.write(payload)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--out", type=Path, default=HERE / "clean-room")
    args = parser.parse_args()
    project = args.project.resolve()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    clean = Path(tempfile.mkdtemp(prefix="harness-clean-room-"))
    checks = []
    steps = []

    def check(name, condition, detail=None):
        if not condition:
            raise AssertionError(f"{name}: {detail!r}")
        checks.append(name)

    def log(name, text):
        (out / f"{name}.log").write_text(text if text.endswith("\n") else text + "\n")

    def run_step(name, command, env, cwd, expect_zero=True, timeout=120):
        started = time.time()
        proc = subprocess.run([str(part) for part in command], cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout)
        log(name, f"$ {' '.join(str(p) for p in command)}\n--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}\nrc={proc.returncode}")
        steps.append({"name": name, "command": [str(p) for p in command], "rc": proc.returncode, "wall_ms": round((time.time() - started) * 1000, 1)})
        if expect_zero and proc.returncode != 0:
            raise AssertionError(f"{name}: rc={proc.returncode} stderr={proc.stderr[-500:]}")
        if not expect_zero and proc.returncode == 0:
            raise AssertionError(f"{name}: expected nonzero exit")
        return proc

    try:
        for sub in ("workspace", "home", "config", "state", "tmp"):
            (clean / sub).mkdir()
        # Copy only released artifacts (binaries, helper adapters, curated catalog).
        for name in ARTIFACTS:
            src = project / name
            if not src.is_file():
                raise SystemExit(f"missing released artifact: {src}")
            shutil.copy2(src, clean / name)
        shutil.copytree(project / "catalog", clean / "catalog")
        inventory = []
        for path in sorted(clean.rglob("*")):
            if path.is_file():
                rel = str(path.relative_to(clean))
                inventory.append({"name": rel, "bytes": path.stat().st_size, "sha256": sha256(path)})
        catalog_files = [row for row in inventory if row["name"].startswith("catalog/")]
        binary_files = [row for row in inventory if not row["name"].startswith("catalog/")]
        (out / "released-artifacts.json").write_text(json.dumps({"artifacts": inventory, "binaries_and_helpers": len(binary_files), "catalog_files": len(catalog_files)}, indent=2) + "\n")
        check("clean room contains all 14 release binaries and helpers", len(binary_files) == len(ARTIFACTS) and all((clean / n).is_file() for n in ARTIFACTS))
        check("clean room catalog files are hashed in the released artifact inventory", len(catalog_files) >= 3 and all(row["bytes"] > 0 for row in catalog_files), catalog_files)

        # Host PATH excludes the repository so no source tree is reachable via PATH.
        host_dirs = ["/usr/local/bin", "/usr/bin", "/bin"]
        for tool in ("rg", "jq", "fzf", "fd", "git", "curl"):
            found = shutil.which(tool)
            if found:
                parent = str(Path(found).resolve().parent)
                if not parent.startswith(str(project)):
                    host_dirs.append(parent)
        path_value = ":".join(dict.fromkeys(host_dirs))
        base_env = {
            "PATH": path_value,
            "HOME": str(clean / "home"),
            "XDG_CONFIG_HOME": str(clean / "config"),
            "XDG_STATE_HOME": str(clean / "state"),
            "XDG_DATA_HOME": str(clean / "data"),
            "XDG_CACHE_HOME": str(clean / "cache"),
            "TMPDIR": str(clean / "tmp"),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        harness = clean / "harness"
        workspace = clean / "workspace"
        (workspace / "LICENSE").write_text("MIT\n")

        # 1. Installer (recommended) + doctor + status from the clean install prefix.
        proc = run_step("01-install-recommended", [harness, "install", "--yes", "--json", "--profile", "recommended"], base_env, workspace)
        plan = json.loads(proc.stdout)
        check("recommended install succeeds", plan["ok"] is True and plan["profile"] == "recommended", plan)
        proc = run_step("02-doctor", [harness, "doctor", "--json"], base_env, workspace)
        doctor = json.loads(proc.stdout)
        check("doctor ok after install", doctor["ok"] is True and doctor["config_present"] is True, doctor)
        proc = run_step("03-status", [harness, "status", "--json"], base_env, workspace)
        status = json.loads(proc.stdout)
        check("status reports recommended search and web-search off", status["status_version"] == 1 and status["installer"]["present"] is True and status["installer"]["capabilities"]["search"] == "ripgrep" and status["installer"]["capabilities"]["web-search"] == "off", status)

        # 2. Coding task through loopback provider: write_file permission + effect + NDJSON.
        provider_server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedProvider)
        provider_server.daemon_threads = True
        threading.Thread(target=provider_server.serve_forever, daemon=True).start()
        provider_env = dict(base_env, HARNESS_PROVIDER="openai", HARNESS_OPENAI_BASE_URL=f"http://127.0.0.1:{provider_server.server_port}/v1", HARNESS_OPENAI_API_KEY="clean-room-key", HARNESS_OPENAI_MODEL="clean-room-model")
        try:
            ScriptedProvider.mode = "write"
            proc = run_step("04-coding-task", [harness, "ask", "--json", "--yes", "--session", "clean-task", "write clean-room.txt"], provider_env, workspace)
            rows = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            events = [row.get("event") for row in rows]
            check("coding task events are permission/tool_result/text/done", events == ["permission", "tool_result", "text", "done"], rows)
            check("coding task wrote workspace file", (workspace / "clean-room.txt").read_text() == "written by clean-room\n" and any(row.get("event") == "tool_result" and row.get("name") == "write_file" for row in rows), rows)
            session_dir = clean / "state" / "harness" / "sessions" / "clean-task"
            log_before = (session_dir / "session.log").stat().st_size
            check("session files created for coding task", (session_dir / "session.log").is_file() and (session_dir / "snapshot.bin").is_file())

            # 3. Resume the same session and verify history continuity.
            ScriptedProvider.mode = "resume"
            proc = run_step("05-resume-session", [harness, "resume", "--yes", "--session", "clean-task", "continue"], provider_env, workspace)
            rows = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            check("resumed session completes with Resumed", any(row.get("event") == "done" and row.get("text") == "Resumed" for row in rows), rows)
            check("resumed session log grew", (session_dir / "session.log").stat().st_size > log_before)
            latest_request = json.dumps(ScriptedProvider.requests[-1], sort_keys=True)
            check("resumed provider request carries prior history and follow-up", "clean-room.txt" in latest_request and "continue" in latest_request and "tool" in latest_request)
        finally:
            provider_server.shutdown()
            provider_server.server_close()

        # 4. Plugin install/call, switch to web-search, remove.
        proc = run_step("06-plugin-install-echo", [harness, "install", "--yes", "--json", "--profile", "custom", "--plugin", "echo@1.0.0", "--set", "search=native"], base_env, workspace)
        plan = json.loads(proc.stdout)
        check("echo plugin install plan ok", plan["ok"] is True and any(p["id"] == "echo" for p in plan["plugins"]), plan)
        proc = run_step("07-extension-call-echo", [harness, "extension", "call", "echo", "echo", "echo", "clean-room-echo", "--json", "--yes"], base_env, workspace)
        call = json.loads(proc.stdout)
        check("echo plugin returns payload", call["ok"] is True and call["payload"] == "clean-room-echo", call)
        proc = run_step("08-extension-remove-echo", [harness, "extension", "remove", "echo", "--json"], base_env, workspace)
        check("echo plugin removed from extension lock", json.loads(proc.stdout)["extensions"] == [], proc.stdout)

        web_auth = clean / "web-search-auth"
        web_auth.write_text("Authorization: Bearer clean-room-web\n")
        os.chmod(web_auth, 0o600)
        web_env = dict(base_env, HARNESS_WEB_SEARCH_BASE_URL="http://127.0.0.1:9", HARNESS_WEB_SEARCH_AUTH_FILE=str(web_auth), HARNESS_WEB_SEARCH_TIMEOUT_MS="1000")
        proc = run_step("09-plugin-switch-web-search", [harness, "install", "--yes", "--json", "--profile", "custom", "--plugin", "web-search@1.0.0", "--set", "web-search=curl", "--set", "search=native"], web_env, workspace)
        plan = json.loads(proc.stdout)
        check("web-search plugin install plan ok", plan["ok"] is True and any(p["id"] == "web-search" for p in plan["plugins"]), plan)
        proc = run_step("10-doctor-after-switch", [harness, "doctor", "--json"], web_env, workspace)
        doctor = json.loads(proc.stdout)
        check("doctor ok after plugin switch", doctor["ok"] is True and doctor["extension_issues"] == [], doctor)
        proc = run_step("11-status-after-switch", [harness, "status", "--json"], web_env, workspace)
        status = json.loads(proc.stdout)
        check("status shows web-search plugin enabled/trusted", [e["id"] for e in status["extensions"]] == ["web-search"] and status["extensions"][0]["enabled"] is True and status["extensions"][0]["trusted"] is True, status)

        proc = run_step("12-config-remove-plugin-selection", [harness, "install", "--yes", "--json", "--profile", "custom", "--set", "web-search=off", "--set", "search=native"], base_env, workspace)
        install_config = json.loads((clean / "config" / "harness" / "installer" / "config.json").read_text())
        selected = {row["capability"]: row["backend"] for row in install_config["selections"]}
        check("installer clears plugin selection and capability choices", json.loads(proc.stdout)["ok"] is True and install_config["plugins"] == [] and selected.get("web-search") == "off" and selected.get("search") == "native", install_config)
        proc = run_step("13-extension-remove-web-search", [harness, "extension", "remove", "web-search", "--json"], base_env, workspace)
        check("web-search plugin removed from extension lock", json.loads(proc.stdout)["extensions"] == [], proc.stdout)
        proc = run_step("14-doctor-after-remove", [harness, "doctor", "--json"], base_env, workspace)
        doctor = json.loads(proc.stdout)
        check("doctor ok after plugin removal", doctor["ok"] is True and doctor["extension_issues"] == [] and json.loads(run_step("14b-status-after-remove", [harness, "status", "--json"], base_env, workspace).stdout)["extensions"] == [], doctor)

        # 5. Upgrade rejection and failed install/config-commit rollback.
        proc = run_step("15-baseline-echo-install", [harness, "install", "--yes", "--json", "--profile", "custom", "--plugin", "echo@1.0.0", "--set", "search=native"], base_env, workspace)
        check("baseline echo install ok", json.loads(proc.stdout)["ok"] is True, proc.stdout)
        config_path = clean / "config" / "harness" / "installer" / "config.json"
        lock_path = clean / "config" / "harness" / "extensions" / "lock.json"
        config_before = config_path.read_bytes()
        lock_before = lock_path.read_bytes()
        catalog_json = json.loads(subprocess.run([harness, "catalog", "--json"], env=base_env, cwd=workspace, capture_output=True, text=True, check=True).stdout)
        upgrade_root = clean / "tmp" / "upgrade-catalog"
        artifact_rel = "plugins/echo/2.0.0/bin/harness-echo"
        manifest_rel = "plugins/echo/2.0.0/manifest.json"
        (upgrade_root / "plugins/echo/2.0.0/bin").mkdir(parents=True)
        shutil.copy2(clean / "catalog/plugins/echo/1.0.0/bin/harness-echo", upgrade_root / artifact_rel)
        upgrade_manifest = {
            "id": "echo", "version": "2.0.0", "api_version": 1, "entry_point": "bin/harness-echo",
            "capabilities": ["echo"], "permissions": [], "dependencies": [],
            "sha256": sha256(upgrade_root / artifact_rel), "config_schema": {"type": "object", "properties": {}},
        }
        upgrade_manifest_bytes = json.dumps(upgrade_manifest, separators=(",", ":")).encode()
        (upgrade_root / manifest_rel).write_bytes(upgrade_manifest_bytes)
        import hashlib
        catalog_json["plugins"] = [{
            "id": "echo", "version": "2.0.0", "manifest": manifest_rel, "artifact": artifact_rel,
            "sha256": sha256(upgrade_root / artifact_rel), "manifest_sha256": hashlib.sha256(upgrade_manifest_bytes).hexdigest(), "project": False,
        }]
        upgrade_catalog = upgrade_root / "catalog.json"
        upgrade_catalog.write_text(json.dumps(catalog_json, separators=(",", ":")))
        rejected = run_step("15a-upgrade-rejected", [harness, "install", "--yes", "--json", "--profile", "custom", "--plugin", "echo@2.0.0", "--set", "search=native", "--catalog", str(upgrade_catalog)], base_env, workspace, expect_zero=False)
        if not rejected.stdout.strip():
            raise SystemExit(f"upgrade rejection produced no JSON: rc={rejected.returncode} stderr={rejected.stderr!r} log={(out / '15a-upgrade-rejected.log').read_text()[-1200:]}")
        rejected_plan = json.loads(rejected.stdout)
        check("in-place extension update is rejected and state preserved", rejected.returncode != 0 and rejected_plan["ok"] is False and rejected_plan["plugins"][0]["status"] == "update-rejected" and config_path.read_bytes() == config_before and lock_path.read_bytes() == lock_before, rejected_plan)
        proc = run_step("15b-call-after-rejected-update", [harness, "extension", "call", "echo", "echo", "echo", "baseline-intact", "--json", "--yes"], base_env, workspace)
        check("installed echo remains callable after rejected update", json.loads(proc.stdout)["ok"] is True and json.loads(proc.stdout)["payload"] == "baseline-intact", proc.stdout)
        installer_dir = config_path.parent
        saved_mode = installer_dir.stat().st_mode & 0o777
        installer_dir.chmod(0o500)
        try:
            failed = run_step("16-failed-config-commit", [harness, "install", "--yes", "--json", "--profile", "custom", "--plugin", "echo@1.0.0", "--plugin", "web-search@1.0.0", "--set", "web-search=curl", "--set", "search=native"], web_env, workspace, expect_zero=False)
        finally:
            installer_dir.chmod(saved_mode)
        check("failed config commit returns nonzero and reports apply failure", failed.returncode != 0 and "apply failed" in failed.stderr, (failed.returncode, failed.stderr))
        check("failed config commit rollback preserves config and extension lock bytes", config_path.read_bytes() == config_before and lock_path.read_bytes() == lock_before)
        check("failed config commit rollback removed fresh web-search install", not (clean / "config" / "harness" / "extensions" / "web-search").exists())
        proc = run_step("17-doctor-after-rollback", [harness, "doctor", "--json"], base_env, workspace)
        doctor = json.loads(proc.stdout)
        check("doctor ok after rollback", doctor["ok"] is True and doctor["extension_issues"] == [], doctor)
        proc = run_step("18-call-after-rollback", [harness, "extension", "call", "echo", "echo", "echo", "still-working", "--json", "--yes"], base_env, workspace)
        call = json.loads(proc.stdout)
        check("echo still works after failed config commit rollback", call["ok"] is True and call["payload"] == "still-working", call)

        # 5b. Extension update success and failed-upgrade rollback in the clean room.
        update_root = clean / "tmp" / "extension-update"
        (update_root / "bin").mkdir(parents=True)
        shutil.copy2(clean / "catalog/plugins/echo/1.0.0/bin/harness-echo", update_root / "bin/harness-echo")
        base_manifest = json.loads((clean / "catalog/plugins/echo/1.0.0/manifest.json").read_text())
        v2_manifest = dict(base_manifest, version="2.0.0", sha256=sha256(update_root / "bin/harness-echo"))
        v2_manifest_path = update_root / "manifest-v2.json"
        v2_manifest_path.write_text(json.dumps(v2_manifest, separators=(",", ":")))
        v2_manifest_path.chmod(0o644)
        proc = run_step("18a-extension-update-v2", [harness, "extension", "update", str(v2_manifest_path), str(update_root / "bin/harness-echo"), "--json"], base_env, workspace)
        updated_lock = json.loads(proc.stdout)
        check("clean-room extension update installs v2",
              any(e["manifest"]["id"] == "echo" and e["manifest"]["version"] == "2.0.0" for e in updated_lock["extensions"]), updated_lock)
        v2_entry = clean / "config/harness/extensions/echo/2.0.0/bin/harness-echo"
        check("clean-room extension update keeps update state private", v2_entry.is_file() and (v2_entry.stat().st_mode & 0o777) == 0o700)
        bad_manifest = dict(v2_manifest, version="3.0.0", sha256="0" * 64)
        bad_manifest_path = update_root / "manifest-bad.json"
        bad_manifest_path.write_text(json.dumps(bad_manifest, separators=(",", ":")))
        bad_manifest_path.chmod(0o644)
        bad_update = run_step("18b-extension-bad-update", [harness, "extension", "update", str(bad_manifest_path), str(update_root / "bin/harness-echo"), "--json"], base_env, workspace, expect_zero=False)
        lock_now = json.loads(lock_path.read_text())
        check("clean-room failed extension update preserves previous version",
              bad_update.returncode != 0 and any(e["manifest"]["id"] == "echo" and e["manifest"]["version"] == "2.0.0" for e in lock_now["extensions"]), lock_now)
        proc = run_step("18c-extension-call-v2", [harness, "extension", "call", "echo", "echo", "echo", "updated-still-works", "--json", "--yes"], base_env, workspace)
        check("clean-room updated plugin remains callable after failed update",
              json.loads(proc.stdout).get("payload") == "updated-still-works", proc.stdout)

        # 6. Black-box ACP repository test driver against clean released binaries (no TUI internals).
        acp_out = out / "acp-integration.json"
        acp_run = subprocess.run(
            [sys.executable, str(project / "tests/acp_integration.py"), str(harness), str(clean / "harness-acp"), "--output", str(acp_out)],
            cwd=str(clean), env=base_env, capture_output=True, text=True, timeout=300,
        )
        log("19-acp-blackbox-driver", f"command: {sys.executable} {project / 'tests/acp_integration.py'} {harness} {clean / 'harness-acp'}\n--- stdout ---\n{acp_run.stdout}\n--- stderr ---\n{acp_run.stderr}\nrc={acp_run.returncode}")
        steps.append({"name": "19-acp-blackbox-driver", "command": [str(project / "tests/acp_integration.py"), str(harness), str(clean / "harness-acp")], "rc": acp_run.returncode})
        check("black-box ACP repository test driver passes against clean binaries", acp_run.returncode == 0 and acp_out.is_file())
        acp_report = json.loads(acp_out.read_text())
        check("black-box ACP repository test driver report ok", acp_report.get("ok") is True and len(acp_report.get("checks", [])) > 0, acp_report.get("ok"))
        check("clean-room extension update rollback step ran", any(row["name"] == "18b-extension-bad-update" for row in steps))

        # 7. Standalone stdlib-only external client against clean released binaries.
        external_out = out / "external-acp-client.json"
        external_run = subprocess.run(
            [sys.executable, str(project / "tests/external_acp_client.py"),
             "--project", str(project), "--harness", str(harness),
             "--acp", str(clean / "harness-acp"), "--output", str(external_out)],
            cwd=str(clean), env=base_env, capture_output=True, text=True, timeout=120,
        )
        log("20-external-acp-client", f"command: external client against clean binaries\n--- stdout ---\n{external_run.stdout}\n--- stderr ---\n{external_run.stderr}\nrc={external_run.returncode}")
        steps.append({"name": "20-external-acp-client", "command": ["tests/external_acp_client.py"], "rc": external_run.returncode})
        check("standalone external ACP client passes against clean binaries",
              external_run.returncode == 0 and external_out.is_file(), (external_run.returncode, external_run.stdout[-300:], external_run.stderr[-300:]))
        external_report = json.loads(external_out.read_text())
        check("standalone external ACP client report ok",
              external_report.get("ok") is True and len(external_report.get("checks", [])) >= 8, external_report.get("checks"))

        # 8. Every installer profile in its own fresh clean room/environment.
        profiles_root = clean / "profile-runs"
        profile_plans = {}
        for profile in ("minimal", "recommended", "blood-only", "classic", "custom"):
            profile_root = profiles_root / profile
            for name in ("home", "config", "state", "data", "cache", "tmp", "workspace"):
                (profile_root / name).mkdir(parents=True)
            (profile_root / "workspace/a.txt").write_text("hello profile\n")
            (profile_root / "workspace/LICENSE").write_text("MIT\n")
            profile_env = {
                "PATH": path_value,
                "HOME": str(profile_root / "home"),
                "XDG_CONFIG_HOME": str(profile_root / "config"),
                "XDG_STATE_HOME": str(profile_root / "state"),
                "XDG_DATA_HOME": str(profile_root / "data"),
                "XDG_CACHE_HOME": str(profile_root / "cache"),
                "TMPDIR": str(profile_root / "tmp"),
                "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8",
            }
            proc = run_step(f"21-profile-{profile}-install", [harness, "install", "--yes", "--json", "--profile", profile], profile_env, profile_root / "workspace")
            plan = json.loads(proc.stdout)
            check(f"clean-room profile {profile} install ok", plan.get("ok") is True and plan.get("profile") == profile, plan)
            proc = run_step(f"21-profile-{profile}-doctor", [harness, "doctor", "--json"], profile_env, profile_root / "workspace")
            doctor = json.loads(proc.stdout)
            check(f"clean-room profile {profile} doctor ok", doctor.get("ok") is True and doctor.get("config_present") is True, doctor)
            proc = run_step(f"21-profile-{profile}-status", [harness, "status", "--json"], profile_env, profile_root / "workspace")
            status = json.loads(proc.stdout)
            check(f"clean-room profile {profile} status matches",
                  status.get("status_version") == 1 and status.get("installer", {}).get("profile") == profile
                  and status.get("installer", {}).get("present") is True, status)
            proc = run_step(f"21-profile-{profile}-coding-task", [harness, "ask", "--json", "--fake", "--yes", "inspect"], profile_env, profile_root / "workspace")
            events = [json.loads(line).get("event") for line in proc.stdout.splitlines() if line.strip()]
            check(f"clean-room profile {profile} fixture task runs",
                  events and events[-1] == "done" and any(row == "tool_result" for row in events), events)
            profile_plans[profile] = status.get("installer", {}).get("capabilities", {})

        # 9. Clean-room boundary assertion: no source tree/store in the room.
        top = sorted(p.name for p in clean.iterdir())
        forbidden_names = {"app", "core", "tests", "evidence", ".git", ".blood", "manager", "runtime", "native", "docs"}
        forbidden = [str(p.relative_to(clean)) for p in clean.rglob("*") if forbidden_names & set(p.relative_to(clean).parts)]
        check("clean room has no source tree/.git/.blood anywhere", forbidden == [], forbidden[:10] or top)

        report = {
            "ok": True,
            "clean_room_scope": "only released binaries/helpers and catalog copied; no source, .git, or .blood",
            "clean_room_top": top,
            "host_tools_path": path_value,
            "released_artifacts": len(inventory),
            "steps": steps,
            "acp_checks": len(acp_report.get("checks", [])),
            "external_acp_checks": len(external_report.get("checks", [])),
            "profile_runs": profile_plans,
            "checks": checks,
        }
        (out / "clean-room.json").write_text(json.dumps(report, indent=2) + "\n")
        print(f"ok: {len(checks)} clean-room checks; black-box ACP driver checks: {len(acp_report.get('checks', []))}")
        return 0
    finally:
        shutil.rmtree(clean, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
