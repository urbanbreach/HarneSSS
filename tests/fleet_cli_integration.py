#!/usr/bin/env python3
"""Built-binary fleet (each/race) and subagent tool integration on Linux x86-64."""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from harness_support import DEFAULT_ENV, check as support_check, json_lines, run_process
from provider_support import (
    ProviderHandlerBase,
    openai_final,
    prompt_of,
    start_loopback,
    tool_opening,
)

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "harness")
SECRET = "provider-fleet-secret-5af3"
PROVIDER_STATE = {"requests": [], "lock": threading.Lock()}


def task_args():
    return {
        "tasks": [
            {"title": "Alpha", "prompt": "subtask alpha"},
            {"title": "Beta", "prompt": "subtask beta"},
        ]
    }


class ProviderHandler(ProviderHandlerBase):
    secrets = SECRET

    def do_POST(self):
        body = self.read_body()
        with PROVIDER_STATE["lock"]:
            PROVIDER_STATE["requests"].append(body)
        if not self.authorized():
            self.reject()
            return
        prompt, has_tool = prompt_of(body, False)
        if prompt == "spawn":
            if has_tool:
                self.send_sse_reply(openai_final("parent final"))
            else:
                self.send_sse_reply(tool_opening("task", task_args(), False))
            return
        if prompt.startswith("subtask "):
            self.send_sse_reply(openai_final("subreport for " + prompt.split(" ", 1)[1]))
            return
        if prompt.startswith("patch-subdir") or prompt.startswith("patch-journal"):
            if has_tool:
                self.send_sse_reply(openai_final("patched"))
            else:
                self.send_sse_reply(tool_opening("write_file", {"path": "rootfile.txt", "content": "made\n"}, False))
            return
        self.send_sse_reply(openai_final("done " + prompt))


SERVER, BASE = start_loopback(ProviderHandler)
TMP = tempfile.TemporaryDirectory(prefix="harness-fleet-it-")
ROOT = Path(TMP.name)
HOME = ROOT / "home"
WORKSPACE = ROOT / "workspace"
CONFIG = ROOT / "config"
STATE = ROOT / "state"
for directory in (HOME, WORKSPACE, CONFIG, STATE):
    directory.mkdir(parents=True, exist_ok=True)
for name in ("a", "b", "c"):
    (WORKSPACE / name).write_text(name + "\n")


def env():
    value = dict(DEFAULT_ENV)
    value.update({
        "HOME": str(HOME),
        "XDG_CONFIG_HOME": str(CONFIG),
        "XDG_STATE_HOME": str(STATE),
        "HARNESS_OPENAI_BASE_URL": BASE,
        "HARNESS_OPENAI_API_KEY": SECRET,
        "HARNESS_OPENAI_MODEL": "test-model",
    })
    return value


def run_harness(args, stdin=None):
    return run_process([BIN, *args], cwd=WORKSPACE, env=env(), timeout=45, input=stdin)


def main():
    checks = []
    # each + check runs through the cooperative fleet loop and sandboxed shell check
    result = run_harness(["each", "--json", "--sandbox", "off", "--check", "test -f {}", "do {}"],
                         stdin=b"a\nb\n")
    support_check("each exits 0", result.returncode == 0, (result.stdout[:1000], result.stderr[:500]))
    rows = json_lines(result.stdout)
    row_items = {row.get("item"): row for row in rows if "item" in row}
    support_check("each has two ok rows", len(row_items) == 2 and all(r.get("ok") for r in row_items.values()), rows,
                  checks=checks)
    outcome = [row for row in rows if "message" in row]
    support_check("each outcome ok", outcome and outcome[-1]["ok"] and outcome[-1]["rows"] == 2, outcome,
                  checks=checks)

    # failing check reports failure and exits 1
    result = run_harness(["each", "--json", "--sandbox", "off", "--retries", "0", "--check", "false", "do {}"],
                         stdin=b"a\n")
    support_check("each failed check exits 1", result.returncode == 1, result.returncode, checks=checks)
    rows = json_lines(result.stdout)
    support_check("failed check row not ok", any(row.get("item") == "a" and not row.get("ok") for row in rows), rows,
                  checks=checks)

    # race with two tries, first passing check wins
    result = run_harness(["race", "--json", "--sandbox", "off", "-n", "2", "--check", "true", "try fix"])
    support_check("race exits 0", result.returncode == 0, (result.stdout[:1000], result.stderr[:500]))
    rows = json_lines(result.stdout)
    outcome = [row for row in rows if "winner" in row]
    support_check("race outcome has winner", outcome and outcome[-1]["winner"] >= 0 and outcome[-1]["ok"], rows,
                  checks=checks)

    # applying root-relative patches from a repository subdirectory succeeds
    subrepo = ROOT / "subrepo"
    subdir = subrepo / "src" / "sub"
    subdir.mkdir(parents=True)
    (subrepo / "existing.txt").write_text("existing\n")
    subprocess.run(["git", "init", "-q"], cwd=subrepo, check=True)
    subprocess.run(["git", "config", "user.name", "harness"], cwd=subrepo, check=True)
    subprocess.run(["git", "config", "user.email", "harness@example.invalid"], cwd=subrepo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=subrepo, check=True)
    subprocess.run(["git", "commit", "-qm", "initial"], cwd=subrepo, check=True)
    result = run_process([BIN, "race", "--json", "--sandbox", "off", "--permission-mode", "auto", "-n", "1",
                          "--check", "test -f rootfile.txt", "-y", "patch-subdir"],
                         cwd=subdir, env=env(), timeout=60)
    support_check("race from subdirectory exits 0", result.returncode == 0,
                  (result.stdout[:1000], result.stderr[:500]), checks=checks)
    support_check("race from subdirectory applies root-relative patch",
                  (subdir / "rootfile.txt").is_file() and (subdir / "rootfile.txt").read_text() == "made\n",
                  checks=checks)

    # journal records an item only after its patch applies successfully
    jrepo = ROOT / "journal-repo"
    jrepo.mkdir()
    (jrepo / "base.txt").write_text("base\n")
    subprocess.run(["git", "init", "-q"], cwd=jrepo, check=True)
    subprocess.run(["git", "config", "user.name", "harness"], cwd=jrepo, check=True)
    subprocess.run(["git", "config", "user.email", "harness@example.invalid"], cwd=jrepo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=jrepo, check=True)
    subprocess.run(["git", "commit", "-qm", "initial"], cwd=jrepo, check=True)
    marker = ROOT / "journal-marker"
    original_target = jrepo / "rootfile.txt"
    check_command = (
        f"if [ ! -f {shlex.quote(str(marker))} ]; then "
        f"echo conflict > {shlex.quote(str(original_target))}; touch {shlex.quote(str(marker))}; fi; "
        "test -f rootfile.txt"
    )
    journal_args = [BIN, "each", "--json", "--sandbox", "off", "--permission-mode", "auto",
                    "--isolated", "--apply", "-c", "--check", check_command, "patch-journal"]
    first = run_process(journal_args, cwd=jrepo, env=env(), timeout=60, input=b"item1\n")
    support_check("journal apply failure exits 1", first.returncode == 1 and original_target.exists(),
                  (first.returncode, first.stdout[:1000], first.stderr[:500]), checks=checks)
    original_target.unlink()
    second = run_process(journal_args, cwd=jrepo, env=env(), timeout=60, input=b"item1\n")
    second_rows = json_lines(second.stdout)
    support_check("journal does not skip failed apply on continue",
                  second.returncode == 0 and any(row.get("item") == "item1" and row.get("ok") for row in second_rows)
                  and (jrepo / "rootfile.txt").is_file()
                  and (jrepo / "rootfile.txt").read_text() == "made\n",
                  (second.returncode, second.stdout[:1000], second.stderr[:500]), checks=checks)

    # task tool end-to-end through ask (needs harness-runtime sibling)
    result = run_harness(["ask", "--json", "--yes", "--sandbox", "off", "spawn"])
    support_check("task ask exits 0", result.returncode == 0, (result.stdout[:1000], result.stderr[:500]))
    rows = json_lines(result.stdout)
    tool_rows = [row for row in rows if row.get("event") == "tool_result" and row.get("name") == "task"]
    support_check("one task tool result", len(tool_rows) == 1, rows, checks=checks)
    content = tool_rows[0].get("content", "") if tool_rows else ""
    support_check("task result has both subreports",
                  "Ran 2 agents" in content and "## Alpha" in content and "## Beta" in content
                  and "subreport for alpha" in content and "subreport for beta" in content,
                  content[:2000], checks=checks)
    support_check("parent final arrived", any(row.get("event") == "text" and "parent final" in row.get("delta", "")
                                              for row in rows) or "parent final" in result.stdout.decode(errors="replace"),
                  rows[-3:], checks=checks)
    print(f"ok: fleet/subagent integration passed ({len(checks)} checks)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        SERVER.shutdown()
        TMP.cleanup()
