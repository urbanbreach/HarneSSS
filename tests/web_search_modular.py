#!/usr/bin/env python3
"""Modular routing, transport, permission, and process-safety checks."""
import argparse
import json
import os
from pathlib import Path
import signal
import select
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))
from web_search_oracle import compact, fake_response, read_frame, request_frame, scan_files
from web_search_server import WebServer
from web_search_harness import HarnessFixture
from harness_support import require, write_report

SECRET = "modular-secret-key"


def stat_fields(text):
    return text[text.rfind(")") + 2:].split()


def process_rows(root_pid):
    rows = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = stat_fields((entry / "stat").read_text())
            rows[int(entry.name)] = {"ppid": int(fields[1]), "state": fields[0]}
        except (FileNotFoundError, ProcessLookupError, IndexError, ValueError):
            pass
    selected = {}
    frontier = [root_pid]
    while frontier:
        pid = frontier.pop()
        if pid in selected or pid not in rows:
            continue
        selected[pid] = rows[pid]
        frontier.extend(child for child, row in rows.items() if row["ppid"] == pid)
    return selected


def proc_bytes(pid, name):
    try:
        return Path(f"/proc/{pid}/{name}").read_bytes()
    except (FileNotFoundError, ProcessLookupError, PermissionError):
        return b""


def process_fields(pid):
    stat = proc_bytes(pid, "stat")
    if not stat:
        return None
    return stat_fields(stat.decode())


def process_group(pid):
    fields = process_fields(pid)
    return int(fields[2]) if fields else None


def process_state(pid):
    fields = process_fields(pid)
    return fields[0] if fields else None


def wait_for(predicate, timeout, interval=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


def start_process(command, *, cwd=None, env=None, stdin=False):
    return subprocess.Popen([str(part) for part in command], cwd=cwd, env=env,
                            stdin=subprocess.PIPE if stdin else None,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=True)


def send_frame(process, frame_id, capability, operation, payload):
    process.stdin.write(request_frame(frame_id, capability, operation, payload))
    process.stdin.flush()


def read_json_frame(stream, timeout=None):
    data = read_frame_timeout(stream, timeout) if timeout is not None else read_frame(stream)
    return json.loads(data)


def read_frame_timeout(stream, timeout):
    ready, _, _ = select.select([stream], [], [], timeout)
    if not ready:
        raise AssertionError("timed out waiting for sidecar frame")
    return read_frame(stream)


def probe_script(sidecar, marker, env_log):
    return f'''#!/usr/bin/python3
import json, os
from pathlib import Path
Path({str(marker)!r}).write_text("spawned")
Path({str(env_log)!r}).write_text(json.dumps(dict(os.environ), sort_keys=True))
os.execv({str(sidecar)!r}, [{str(sidecar)!r}])
'''.encode()


def stop(process):
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            process.kill()
    process.communicate(timeout=5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("harness", nargs="?", type=Path, default=Path("harness"))
    parser.add_argument("manager", nargs="?", type=Path, default=Path("harness-manager"))
    parser.add_argument("sidecar", nargs="?", type=Path, default=Path("harness-web-search"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    checks = []

    def check(name, condition):
        require(condition, name)
        checks.append(name)
        print(f"ok: {name}")

    with tempfile.TemporaryDirectory(prefix="harness web search modular ") as temporary:
        fixture = HarnessFixture(temporary, args.harness, args.manager, args.sidecar)
        fake_request = {"query": "hello", "limit": 2, "backend": "fake"}
        payload = compact(fake_request).decode()
        server = WebServer()
        auth = fixture.auth(text="Authorization: Bearer " + SECRET + "\n")
        try:
            # Direct frame protocol is tested independently of the CLI and manager.
            direct_env = dict(fixture.env, PROVIDER_SECRET=SECRET)
            direct = start_process([fixture.sidecar], cwd=fixture.root, env=direct_env, stdin=True)
            try:
                send_frame(direct, 0, "", "hello", "")
                hello = read_json_frame(direct.stdout)
                check("direct frame handshake", hello["id"] == 0 and hello["ok"] and json.loads(hello["payload"]) == ["web-search"])
                send_frame(direct, 1, "web-search", "search", payload)
                response = read_json_frame(direct.stdout)
                check("direct frame fake response", response["ok"] and json.loads(response["payload"]) == fake_response(2))
                send_frame(direct, 2, "web-search", "search", "{")
                malformed = read_json_frame(direct.stdout)
                check("direct malformed payload is categorized", not malformed["ok"] and malformed["error"].startswith("invalid:"))
                direct.stdin.close()
                direct.wait(timeout=5)
                check("direct sidecar clean EOF and secret-free stderr", direct.returncode == 0 and SECRET.encode() not in direct.stderr.read())
            finally:
                stop(direct)

            equals_fixture = HarnessFixture(Path(temporary) / "equals=config", args.harness, args.manager, args.sidecar)
            equals_result = equals_fixture.call(fake_request)
            check("web entry path containing equals is refused before env or spawn",
                  equals_result.returncode == 2 and b"unsupported equals" in equals_result.stderr
                  and b"env:" not in equals_result.stderr)

            # A backend timeout reaps curl without killing the resident; the
            # same resident must accept a subsequent frame.
            cancel_server = WebServer()
            cancel_server.reset(delay=5.0)
            cancel_env = fixture.backend_env(cancel_server, auth, timeout="1000", extra={"PROVIDER_SECRET": SECRET})
            resident = start_process([fixture.sidecar], cwd=fixture.root, env=cancel_env, stdin=True)
            try:
                send_frame(resident, 0, "", "hello", "")
                read_frame_timeout(resident.stdout, 3)
                cancel_request = {"query": "cancel", "limit": 1, "backend": "curl"}
                send_frame(resident, 1, "web-search", "search", compact(cancel_request).decode())
                cancel_server.wait_request()

                def find_curl():
                    for pid in process_rows(resident.pid):
                        if b"/usr/bin/curl" in proc_bytes(pid, "cmdline"):
                            return pid
                    return None

                cancel_curl = wait_for(find_curl, 3)
                check("resident timeout has a curl child to reap", cancel_curl is not None)
                timed = read_json_frame(resident.stdout, 5)
                check("resident maps backend deadline to timeout", not timed["ok"] and timed["error"].startswith("timeout:"))
                check("curl is gone and non-zombie while sidecar remains alive", process_state(cancel_curl) is None and resident.poll() is None)
                send_frame(resident, 2, "web-search", "search", payload)
                following = read_json_frame(resident.stdout, 3)
                check("resident accepts a frame after curl reap", following["ok"] and json.loads(following["payload"]) == fake_response(2))
                resident.stdin.close()
                resident.wait(timeout=5)
            finally:
                stop(resident)
                cancel_server.close()

            harness_discover = fixture.run("extension", "discover", "--json")
            manager_discover = fixture.run("discover", "--json", binary=fixture.manager)
            check("manager and harness discovery agree", (harness_discover.returncode, harness_discover.stdout) == (manager_discover.returncode, manager_discover.stdout))
            harness_call = fixture.call(fake_request)
            manager_call = fixture.call(fake_request, binary=fixture.manager)
            check("manager-routed call preserves envelope", harness_call.stdout == manager_call.stdout and manager_call.returncode == 0)

            # A genuinely non-web, non-network extension retains no---yes behavior.
            echo = Path(__file__).parent / "fixtures" / "web_search_echo.py"
            fixture.install(echo.read_bytes(), identifier="plain-echo", permissions=[], capability="echo")
            plain = fixture.call("hello", identifier="plain-echo", capability="echo", operation="echo", yes=False, json_output=False)
            check("non-web non-network extension needs no approval", plain.returncode == 0 and plain.stdout == b"hello\n")

            lock_path = fixture.config / "harness" / "extensions" / "lock.json"

            def set_web_search_trust(trusted):
                lock = json.loads(lock_path.read_text())
                for row in lock["extensions"]:
                    if row["manifest"]["id"] == "web-search":
                        row["trusted"] = trusted
                lock_path.write_text(json.dumps(lock, separators=(",", ":")))

            fixture.run("extension", "disable", "web-search", "--json")
            disabled = fixture.call(fake_request)
            check("disabled lock entry remains refused", disabled.returncode == 1 and b"disabled or untrusted" in disabled.stderr)
            fixture.run("extension", "enable", "web-search", "--json")
            set_web_search_trust(False)
            untrusted = fixture.call(fake_request)
            check("untrusted lock entry remains refused", untrusted.returncode == 1 and b"disabled or untrusted" in untrusted.stderr)
            set_web_search_trust(True)

            # The probe is executed only after the runtime permission check.
            marker = fixture.root / "probe spawned"
            env_log = fixture.root / "probe environment.json"
            probe_dir = fixture.config / "harness" / "extensions" / "web-search-probe" / "1.0.0"
            probe_dir.mkdir(parents=True, exist_ok=True)
            probe_sidecar = probe_dir / "plugin-bin"
            shutil.copy2(fixture.sidecar, probe_sidecar)
            probe_sidecar.chmod(0o755)
            probe = probe_script(probe_sidecar, marker, env_log)
            fixture.install(probe, identifier="web-search-probe")
            probe_env = dict(fixture.env, PROVIDER_SECRET=SECRET, OPENAI_API_KEY=SECRET)
            denied = fixture.call(fake_request, identifier="web-search-probe", yes=False, env=probe_env)
            check("permission denial happens before spawn", denied.returncode == 3 and not marker.exists() and not env_log.exists())
            approved = fixture.call(fake_request, identifier="web-search-probe", env=probe_env)
            check("approved probe executes", approved.returncode == 0 and marker.exists() and env_log.exists())
            raw_env = env_log.read_bytes()
            child_env = json.loads(raw_env)
            check("resident environment scrubs provider secrets", SECRET.encode() not in raw_env and "PROVIDER_SECRET" not in child_env and "OPENAI_API_KEY" not in child_env)
            check("resident environment is fixed and minimal", child_env.get("PATH") == "/usr/bin:/bin" and child_env.get("HOME") == "/nonexistent" and child_env.get("LANG") == "C.UTF-8" and child_env.get("LC_ALL") == "C.UTF-8" and "HARNESS_MANAGER" not in child_env)
            malicious_env = dict(probe_env, HARNESS_WEB_SEARCH_BASE_URL="http://user:" + SECRET + "@127.0.0.1")
            malicious = fixture.call({"query": "x", "limit": 1, "backend": "curl"}, identifier="web-search-probe", env=malicious_env)
            check("URL userinfo never crosses the resident boundary", malicious.returncode == 3 and "HARNESS_WEB_SEARCH_BASE_URL" not in json.loads(env_log.read_text()) and SECRET.encode() not in env_log.read_bytes())
            plain_marker = fixture.root / "plain web probe spawned"
            plain_env_log = fixture.root / "plain web probe environment.json"
            plain_dir = fixture.config / "harness" / "extensions" / "plain-web" / "1.0.0"
            plain_dir.mkdir(parents=True, exist_ok=True)
            plain_sidecar = plain_dir / "plugin-bin"
            shutil.copy2(fixture.sidecar, plain_sidecar)
            plain_sidecar.chmod(0o755)
            fixture.install(probe_script(plain_sidecar, plain_marker, plain_env_log), identifier="plain-web", permissions=[])
            plain_denied = fixture.call(fake_request, identifier="plain-web", yes=False, env=probe_env)
            check("non-network web-search denies before spawn", plain_denied.returncode == 3 and not plain_marker.exists() and not plain_env_log.exists())
            plain_approved = fixture.call(fake_request, identifier="plain-web", env=probe_env)
            plain_child_env = json.loads(plain_env_log.read_text())
            check("non-network web-search is scrubbed when approved", plain_approved.returncode == 0 and SECRET.encode() not in plain_env_log.read_bytes() and "PROVIDER_SECRET" not in plain_child_env and plain_child_env.get("HOME") == "/nonexistent")

            # Hold curl in a loopback response, inspect its real argv/env, then
            # verify the timeout path kills and reaps the whole resident tree.
            curl_request = {"query": "slow", "limit": 1, "backend": "curl"}
            server.reset(delay=5.0)
            env = fixture.backend_env(server, auth, timeout="1000", extra={"PROVIDER_SECRET": SECRET, "OPENAI_API_KEY": SECRET})
            command = [str(fixture.harness), "extension", "call", "web-search", "web-search", "search", compact(curl_request).decode(), "--json", "--yes"]
            running = start_process(command, cwd=fixture.root, env=env)
            curl_pids = []
            sidecar_pids = []

            def scan_processes():
                for pid in process_rows(running.pid):
                    cmd = proc_bytes(pid, "cmdline")
                    if b"/usr/bin/curl" in cmd:
                        curl_pids.append(pid)
                        continue
                    # P5.4 exec-on-verified-descriptors: the resident now
                    # execs the entry through /proc/self/fd/N, so argv[0]
                    # no longer names the entry path. /proc/<pid>/exe still
                    # resolves to the exec'd inode's own path, which names
                    # the entry file, so identify the sidecar by it.
                    try:
                        exe = os.readlink(f"/proc/{pid}/exe").encode()
                    except (FileNotFoundError, ProcessLookupError, PermissionError):
                        exe = b""
                    if b"plugin binary" in exe and b"web-search" in exe:
                        sidecar_pids.append(pid)
                return curl_pids

            try:
                server.wait_request()
                wait_for(scan_processes, 3)
                check("slow loopback request has an inspectable curl child", bool(curl_pids))
                curl_cmd = proc_bytes(curl_pids[0], "cmdline") if curl_pids else b""
                check("curl receives fd snapshot rather than original auth pathname", b"/proc/self/fd/" in curl_cmd and str(auth).encode() not in curl_cmd)
                check("resident and curl share a cancellation group", bool(sidecar_pids) and all(process_group(pid) == sidecar_pids[0] for pid in curl_pids + sidecar_pids))
                for pid in curl_pids + sidecar_pids:
                    cmd = proc_bytes(pid, "cmdline")
                    environ = proc_bytes(pid, "environ")
                    check(f"pid {pid} argv and env omit auth and provider secrets", SECRET.encode() not in cmd + environ)
                    if pid in curl_pids:
                        keys = {item.split(b"=", 1)[0] for item in environ.split(b"\0") if item}
                        check("curl environment is env -i fixed", keys <= {b"PATH", b"HOME", b"LANG", b"LC_ALL"} and b"HOME=/nonexistent" in environ and b"PATH=/usr/bin:/bin" in environ)
                stdout, stderr = running.communicate(timeout=10)
                check("slow backend maps to timeout exit 4", running.returncode == 4 and SECRET.encode() not in stdout + stderr)
                wait_for(lambda: all(not proc_bytes(pid, "stat") for pid in curl_pids + sidecar_pids), 3, 0.02)
                check("timeout reaps curl and sidecar processes", all(not proc_bytes(pid, "stat") for pid in curl_pids + sidecar_pids))
            finally:
                stop(running)
            check("modular secret scan of temporary files", not scan_files(fixture.root, SECRET, exclude=(auth,)))
        finally:
            server.close()
    write_report(args.output, {"ok": True, "checks": checks}, sort_keys=False, mkdir=False)
    print(f"ok: {len(checks)} web-search modular checks")


if __name__ == "__main__":
    main()
