#!/usr/bin/env python3
"""Small output-verified dispatch benchmark; loopback only."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))
from web_search_oracle import compact, fake_response
from web_search_server import WebServer
from web_search_harness import HarnessFixture


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("harness", nargs="?", type=Path, default=Path("harness"))
    parser.add_argument("manager", nargs="?", type=Path, default=Path("harness-manager"))
    parser.add_argument("sidecar", nargs="?", type=Path, default=Path("harness-web-search"))
    parser.add_argument("--iterations", type=int, default=6)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    assert 1 <= args.iterations <= 32
    with tempfile.TemporaryDirectory(prefix="harness web search benchmark ") as temporary:
        fixture = HarnessFixture(temporary, args.harness, args.manager, args.sidecar)
        server = WebServer()
        expected = fake_response(2)
        server.reset(body=compact(expected))
        auth = fixture.auth()
        try:
            def measure(backend):
                request = {"query": "benchmark", "limit": 2, "backend": backend}
                env = fixture.backend_env(server, auth) if backend == "curl" else None
                digests = []
                started = time.perf_counter_ns()
                for _ in range(args.iterations):
                    result = fixture.call(request, env=env)
                    value, outer = fixture.canonical(result)
                    assert value == expected
                    digests.append(hashlib.sha256(outer["payload"].encode()).hexdigest())
                wall = time.perf_counter_ns() - started
                assert len(set(digests)) == 1
                return {"iterations": args.iterations, "wall_ns": wall,
                        "mean_ns": wall // args.iterations, "output_sha256": digests[0],
                        "output_verified": True}

            fake = measure("fake")
            curl = measure("curl")
            assert fake["output_sha256"] == curl["output_sha256"]
            report = {"ok": True, "fake": fake, "loopback_curl": curl,
                      "shared_output_verified": True}
        finally:
            server.close()
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
