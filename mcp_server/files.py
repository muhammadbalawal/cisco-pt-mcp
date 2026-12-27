from __future__ import annotations

from pathlib import Path
from typing import Any


def resolve_pkt_path(path: Any) -> str:
    raw = path.strip() if isinstance(path, str) else ""
    if not raw:
        raise ValueError("path is required, e.g. ~/Documents/lab3.pkt")
    if len(raw) > 1 and raw[0] in "/\\" and raw[1] in "/\\":
        raise ValueError("path must be on this computer, not a network share")
    full = Path(raw).expanduser()
    if not full.is_absolute():
        raise ValueError(f"path must be a full path, e.g. ~/Documents/{full.name}")
    if full.suffix.lower() in {".pka", ".pkz"}:
        raise ValueError(f"only .pkt files are supported, not {full.suffix}")
    if full.suffix.lower() != ".pkt":
        full = full.with_name(full.name + ".pkt")
    return full.as_posix()


async def call_file_tool(bridge, name: str, args: dict) -> dict:
    try:
        path = resolve_pkt_path(args.get("path"))
    except ValueError as exc:
        return {"success": False, "error": str(exc)}
    return await bridge.call_tool(name, {**args, "path": path})
