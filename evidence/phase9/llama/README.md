# Optional llama.cpp router component

`bllama` is a first-party optional Blood client for llama.cpp-compatible router
servers (`http://127.0.0.1:9931` default, or `LLAMA_BASE_URL`) and GGUF model
registries.

Implemented in `bllama/bllama.blood`:

- **Discovery and lifecycle:** `GET /models` (including `?reload=1`),
  `POST /models/load`, `POST /models/unload`, and `POST /models` download,
  using bounded fixed-host curl and a private mode-0600 header file for
  `LLAMA_API_KEY`.
- **Model metadata:** trained/runtime context windows, input/output modalities,
  decision-model detection, and source classification (`preset`, `models-dir`,
  `cache`, `preset-repo`, `preset-draft`, unknown) with stable ordering and
  labels for the model picker/CLI.
- **Thinking capability:** reads `/props?model=<id>&autoload=false` and
  derives `chat-template` effort levels (including `off -> none` when reported)
  or `enable_thinking`-based `qwen-chat-template` levels; unsupported templates
  report reasoning disabled.
- **Registry search/download metadata:** GGUF search with downloads ordering,
  model details with quantization grouping, shard-size aggregation, `mmproj`
  exclusion, and `Q4_K_M`-first ordering. Registry base URL defaults to
  `https://huggingface.co` and honors `HF_ENDPOINT`/`HF_TOKEN`.
- **CLI:** `harness local list|load|unload|download|props|select|search|details`
  routed through `harness-manager` (`manager/local.blood`), preserving JSON and
  text output modes.

Fixtures and checks:

```sh
blood test bllama/bllama_tests.blood --timeout 90        # 4 passed
python3 evidence/phase9/llama/check_cli.py /tmp/p9bin/harness-manager  # all checks passed
```

The loopback fixture `evidence/phase9/llama/fixture_server.py` covers router
endpoints, thinking props modes, source-labeled catalog entries, lifecycle
changes, registry search/details, and Authorization header recording.
