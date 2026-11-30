## What this changes

<!-- What and why. Link the issue if there is one. -->

## How it was tested

- [ ] `uv run --extra dev pytest`
- [ ] `uv run --extra dev ruff check . && uv run --extra dev ruff format --check .`
- [ ] Live check against Packet Tracer (`tests/e2e_live.py` or `tests/pt_call.py`), if the extension or a tool changed

## Checklist

- [ ] A new or renamed tool is updated everywhere listed in AGENTS.md ("Adding a tool")
- [ ] `extension/cisco-pt-mcp.pts` was re-exported from Packet Tracer, not edited by hand
