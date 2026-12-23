#!/usr/bin/env python3
"""Independent fake and loopback-curl conformance for harness-web-search."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))
from web_search_oracle import compact, fake_response, scan_files, valid_url, validate_request
from web_search_server import WebServer
from web_search_harness import HarnessFixture

SECRET = "test-secret-key"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("harness", nargs="?", type=Path, default=Path("harness"))
    parser.add_argument("manager", nargs="?", type=Path, default=Path("harness-manager"))
    parser.add_argument("sidecar", nargs="?", type=Path, default=Path("harness-web-search"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    checks = []

    def check(name, condition):
        if not condition:
            raise AssertionError(name)
        checks.append(name)
        print(f"ok: {name}")

    def error(fixture, result, code, name):
        check(name, result.returncode == code and not result.stdout and bool(result.stderr))
        check(name + " redacts secrets", SECRET.encode() not in result.stdout + result.stderr)

    with tempfile.TemporaryDirectory(prefix="harness web search conformance ") as temporary:
        fixture = HarnessFixture(temporary, args.harness, args.manager, args.sidecar)
        server = WebServer()
        auth = fixture.auth()
        try:
            fake_request = {"query": "hello", "limit": 2, "backend": "fake"}
            validate_request(fake_request, compact(fake_request))
            first = fixture.call(fake_request)
            second = fixture.call(fake_request)
            check("fake determinism includes the outer envelope", first.stdout == second.stdout and first.returncode == 0)
            fake, fake_outer = fixture.canonical(first)
            check("independent fake oracle", fake == fake_response(2))
            plain = fixture.call(fake_request, json_output=False)
            check("non-JSON surface is the canonical payload", plain.returncode == 0 and json.loads(plain.stdout) == fake)
            error(fixture, fixture.call(fake_request, yes=False), 3, "network permission defaults to exit 3")

            for limit in (1, 3, 32):
                request = {"query": "q", "limit": limit, "backend": "fake"}
                value, _ = fixture.canonical(fixture.call(request))
                check(f"fake limit {limit}", value == fake_response(limit) and value["truncated"] == (3 > len(value["results"])))
            maximum = {"query": "q" * 512, "limit": 1, "backend": "fake"}
            check("512-byte query accepted", fixture.call(maximum).returncode == 0)
            for name, request in (
                ("empty query", {"query": "", "limit": 1, "backend": "fake"}),
                ("513-byte query", {"query": "q" * 513, "limit": 1, "backend": "fake"}),
                ("zero limit", {"query": "q", "limit": 0, "backend": "fake"}),
                ("large limit", {"query": "q", "limit": 33, "backend": "fake"}),
                ("wrong backend", {"query": "q", "limit": 1, "backend": "other"}),
                ("payload cannot inject trusted URL", {"query": "q", "limit": 1, "backend": "curl", "base_url": server.url}),
            ):
                error(fixture, fixture.call(request), 2, name)
            oversized_payload = "{\"query\":\"q\",\"limit\":1,\"backend\":\"fake\"}" + (" " * 4096)
            error(fixture, fixture.call(oversized_payload), 2, "oversized canonical payload")

            curl_request = {"query": "hello", "limit": 2, "backend": "curl"}
            error(fixture, fixture.call(curl_request), 3, "curl disabled without trusted configuration")
            error(fixture, fixture.call(curl_request, env=fixture.backend_env(server=server)), 3, "curl disabled without auth file")
            error(fixture, fixture.call(curl_request, env=fixture.backend_env(auth=auth)), 3, "curl disabled without base URL")

            server.reset(body=compact(fake_response(2)))
            env = fixture.backend_env(server, auth, extra={"OPENAI_API_KEY": SECRET, "PROVIDER_SECRET": SECRET})
            for value in ("abc", "0", "10001"):
                server.reset()
                error(fixture, fixture.call(curl_request, env=fixture.backend_env(server, auth, timeout=value)), 2, f"invalid timeout {value}")
                check(f"invalid timeout {value} does not reach backend", not server.records)
            server.reset(body=compact(fake_response(2)))
            curl = fixture.call(curl_request, env=env)
            curl_value, curl_outer = fixture.canonical(curl)
            check("shared fake and loopback-curl envelope", curl_value == fake and curl_outer["payload"] == fake_outer["payload"])
            server.wait_request()
            record = server.records[-1]
            check("curl uses POST /search and canonical stdin body", record["path"] == "/search" and json.loads(record["body"]) == curl_request)
            check("auth header reaches loopback only", record["authorization"] == "Bearer " + SECRET)
            check("curl output contains no auth key", SECRET.encode() not in curl.stdout + curl.stderr)

            server.reset(mode="echo")
            echoed = fixture.call(curl_request, env=env)
            echoed_value, _ = fixture.canonical(echoed)
            check("header values are redacted from successful payloads", "[redacted]" in json.dumps(echoed_value) and SECRET.encode() not in echoed.stdout + echoed.stderr)

            cases = [
                ("malformed response", b"{", 200, "raw", 2),
                ("oversized response", b" " * (64 * 1024 + 1), 200, "raw", 2),
                ("wrong response schema", compact({"results": [], "truncated": "false"}), 200, "raw", 2),
                ("oversized title", compact({"results": [{"title": "t" * 513, "url": "https://example.invalid", "snippet": ""}], "truncated": False}), 200, "raw", 2),
                ("non-loopback result HTTP URL", compact({"results": [{"title": "t", "url": "http://example.invalid/x", "snippet": ""}], "truncated": False}), 200, "raw", 2),
                ("backslash result URL", compact({"results": [{"title": "t", "url": "https://example.invalid/a\\b", "snippet": ""}], "truncated": False}), 200, "raw", 2),
                ("redirect refused", b"ignored", 200, "redirect", 3),
                ("401 maps to denied", b"ignored", 401, "error-secret", 3),
                ("500 maps to backend error", b"ignored", 500, "error-secret", 1),
            ]
            for name, body, status, mode, code in cases:
                server.reset(body=body, status=status, mode=mode)
                result = fixture.call(curl_request, env=env)
                error(fixture, result, code, name)
                if name == "redirect refused":
                    check("redirect is not followed", len(server.records) == 1)

            for name, path in (("missing auth file", fixture.root / "missing auth"), ("bad auth mode", fixture.auth(text="Authorization: Bearer bad-mode-key\n", mode=0o644, name="bad mode auth")), ("malformed auth file", fixture.auth(text="not-a-header\n", name="malformed auth"))):
                server.reset()
                error(fixture, fixture.call(curl_request, env=fixture.backend_env(server, path)), 3, name)
                check(name + " does not reach backend", not server.records)
            link = fixture.root / "auth symlink"
            link.symlink_to(auth)
            server.reset()
            error(fixture, fixture.call(curl_request, env=fixture.backend_env(server, link)), 3, "auth symlink refused")
            check("auth symlink does not reach backend", not server.records)
            actual_parent = fixture.root / "actual auth parent"
            actual_parent.mkdir()
            parent_auth = actual_parent / "parent auth"
            parent_auth.write_text("Authorization: Bearer parent-key\n")
            parent_auth.chmod(0o600)
            linked_parent = fixture.root / "linked auth parent"
            linked_parent.symlink_to(actual_parent, target_is_directory=True)
            server.reset()
            error(fixture, fixture.call(curl_request, env=fixture.backend_env(server, linked_parent / "parent auth")), 3, "auth parent symlink refused")
            check("auth parent symlink does not reach backend", not server.records)
            server.reset()
            error(fixture, fixture.call(curl_request, env=fixture.backend_env("http://example.invalid", auth)), 3, "non-loopback HTTP base URL refused")
            check("non-loopback HTTP base URL does not reach loopback backend", not server.records)
            for suffix in ("?x=1", "#fragment", "\\evil"):
                server.reset()
                error(fixture, fixture.call(curl_request, env=fixture.backend_env(server.url + suffix, auth)), 3, f"base URL suffix {suffix!r} refused")
                check(f"base URL suffix {suffix!r} does not reach backend", not server.records)
            check("independent HTTPS and HTTP URL oracle", valid_url("https://example.com/search") and not valid_url("http://example.com/search") and not valid_url("https://example.com/a\\b"))
            check("no secret in temporary files", not scan_files(fixture.root, SECRET, exclude=(auth,)))
        finally:
            server.close()
    if args.output:
        args.output.write_text(json.dumps({"ok": True, "checks": checks}, indent=2) + "\n")
    print(f"ok: {len(checks)} web-search conformance checks")


if __name__ == "__main__":
    main()
