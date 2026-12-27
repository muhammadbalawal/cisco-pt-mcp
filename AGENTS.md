# AGENTS.md

## What this is

An MCP server (stdio) that lets AI clients drive a running Cisco Packet Tracer.

```
MCP client --stdio--> mcp_server (Python) --Socket.IO on 127.0.0.1:7531--> PT extension (JS) --> Packet Tracer
```

- `mcp_server/server.py`: MCP entry point (`cisco-pt-mcp` script). Logs go to stderr because stdout carries MCP framing.
- `mcp_server/bridge.py`: `PTBridge`, the Socket.IO server. It sends `tool_call` `{tool_call_id, tool_name, tool_input}` and waits for the matching `tool_result`. Several extensions can be connected; each gets a window number (`use_window`, `listWindows`).
- `mcp_server/tools.py`: the tool schemas shown to MCP clients (`TOOLS`) and the internal-only ones (`_INTERNAL_TOOLS`).
- `mcp_server/slots.py`, `pc.py`, `ios.py`, `wireless.py`, `files.py`, `trace.py`, `programs.py`, `windows.py`: Python-side logic for `addModule`, `runPcCommand`, `configureIosDevice`, `connectWireless`, `saveNetwork`/`openNetwork`, `explainPing`, `runDeviceCode`, and `listWindows`.
- `extension/source/interface/interface.js`: the webview that connects to the bridge and runs `$se('runCode', 'return <fn>(<args>);')`.
- `extension/source/userfunctions.js`: the functions that do the real work in Packet Tracer. Each one returns `{ success, ... }`.
- `extension/source/runcode.js`: `runCode`, plus dev mode (`devReload`, `devCall`).
- `extension/cisco-pt-mcp.pts`: the packaged extension that users install.

## Setup and build

```sh
uv sync --extra dev          # create .venv with runtime and dev dependencies from uv.lock
uv run cisco-pt-mcp          # run the server from source (stdio; needs the PT extension to do anything)
uv build                     # build sdist and wheel into dist/
```

`uv.lock` is committed and pins every dependency. After changing dependencies in `pyproject.toml`, run `uv lock` and commit the updated lock file.

## Lint and format

```sh
uv run --extra dev ruff check .          # lint (add --fix to apply safe fixes)
uv run --extra dev ruff format .         # format
```

Ruff settings are in `pyproject.toml`. To run ruff and the other checks on every commit, install the hooks once with `uvx pre-commit install`. Run them on everything with `uvx pre-commit run --all-files`.

CI (`.github/workflows/ci.yml`) runs ruff, pytest on Python 3.10 to 3.13, and a package build on every pull request and every push to `main`.

## Tests

```sh
uv run --extra dev pytest
```

`tests/test_smoke.py` and `tests/test_extension_js.py` run offline, so no Packet Tracer is needed. The second one runs `userfunctions.js` in Node against a fake Packet Tracer and is skipped when Node is not installed.

Live checks are in `tests/e2e_live.py`. They are not part of pytest. The script talks to the bridge directly, without an MCP client, so port 7531 must be free: close any MCP client that is running cisco-pt-mcp first. Then open PT with an empty workspace, open Extensions -> Packet Tracer MCP, and run:

```sh
uv run python tests/e2e_live.py [--cleanup]
```

`tests/e2e_wireless_files.py` checks the device models, Wi-Fi, and saving/opening files the same way. With `--dev` it uses `userfunctions.js` from disk (see Dev mode).

To call a single extension function the same way, use `uv run python tests/pt_call.py <tool> ['<json args>']`. For example, `tests/pt_call.py devCall '{"name": "getWorkspaceImage", "args": ["PNG"]}'`. Image results are saved to `tests/.live/`, which is gitignored.

## Adding a tool

A tool name must be identical everywhere it appears:

1. `mcp_server/tools.py`: add the schema to `TOOLS`. If MCP clients should not see it, add it to `_INTERNAL_TOOLS` instead.
2. `extension/source/userfunctions.js`: add the function. Define it as a global assignment (`myTool = function (...) { ... }`), the same way the existing tools are written, and return `{ success, ... }`.
3. `extension/source/interface/interface.js`: add the ordered argument names to `TOOL_ARGS`. Any tool missing from `TOOL_ARGS` fails with "unsupported tool".
4. `tests/test_smoke.py`: add the name to `EXPECTED_TOOLS`.
5. `README.md`: add a row to the Tools table.

Tools that need logic on the Python side get a branch in `call_tool` in `server.py`. Every other tool is forwarded as-is through `bridge.call_tool`.

## Dev mode (extension)

Dev mode is off unless `cisco-pt-mcp-dev.json` exists in Packet Tracer's user folder (for example `~/Cisco Packet Tracer 9.0.1/cisco-pt-mcp-dev.json`) and contains:

```json
{"sourceDir": "/path/to/cisco-pt-mcp/extension/source"}
```

- `devReload()` re-evaluates `userfunctions.js` from `sourceDir`.
- `devCall(name, args)` calls any extension function by name, which lets you test a new function before it is added to `TOOL_ARGS`.
- Neither function is in `tools.py`, so MCP clients cannot call them. Call them through `PTBridge.call_tool`, the same way `e2e_live.py` does.
- Only `userfunctions.js` hot-reloads. Changes to `runcode.js`, `interface.js`, `main.js`, and the other extension files have to be pasted into Packet Tracer by hand.

## Releasing

The version is set in `pyproject.toml`, `mcp_server/__init__.py`, and `server.json` (twice), and tests check that they match. Pushing a `v*` tag publishes to PyPI and then to the official MCP registry (`.github/workflows/publish.yml`).

## Rules

- Never edit `extension/cisco-pt-mcp.pts` by hand.
- Keep changes small.
- Run `uv run --extra dev pytest` and `uv run --extra dev ruff check . && uv run --extra dev ruff format --check .` before reporting anything as done.
