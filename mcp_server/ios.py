"""configureIosDevice — run IOS commands through the device console.

The extension types each command into the router or switch console line,
which records it in Packet Tracer's command log and makes its output
readable. Ordinary commands finish at once. Slow ones (``ping``,
``traceroute``) keep printing after the call returns, so this module
drives the extension step by step and waits for those to finish:

    prepare -> send -> (read until done) -> send ... -> finish

Extensions older than this protocol do not know ``iosSession``; for those
the single-call ``configureIosDevice`` is used instead.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

DEFAULT_COMMAND_TIMEOUT_MS = 30000
MAX_COMMAND_TIMEOUT_MS = 120000
POLL_INTERVAL_S = 0.4


def split_commands(commands: Any) -> list[str]:
    """Accept a newline-separated string or a list of strings."""
    if commands is None:
        return []
    if isinstance(commands, str):
        return commands.splitlines()
    if isinstance(commands, (list, tuple)):
        out: list[str] = []
        for item in commands:
            out.extend(str(item).splitlines())
        return out
    return str(commands).splitlines()


def summarize(device_name: str, results: list[dict], finished: dict | None) -> dict:
    ran = [r for r in results if not r.get("skipped")]
    rejected = [r for r in ran if r.get("rejected")]
    timed_out = [r for r in ran if r.get("timedOut")]
    saved = bool(finished and finished.get("saved"))

    message = f"{len(ran)} command(s) run on {device_name}"
    if rejected:
        message += f", {len(rejected)} rejected by IOS"
    if timed_out:
        message += f", {len(timed_out)} timed out"
    if saved:
        message += "; configuration saved"

    summary: dict[str, Any] = {
        "success": not rejected and not timed_out,
        "message": message,
        "results": results,
        "saved": saved,
    }
    problems = []
    if rejected:
        problems.append(
            f"{len(rejected)} of {len(ran)} command(s) were rejected by IOS "
            f"(see results[].output for the reason)"
        )
    if timed_out:
        problems.append(
            f"{len(timed_out)} command(s) did not finish in time and were stopped"
        )
    if problems:
        summary["error"] = "; ".join(problems) + ". The other commands were applied."
    return summary


def _unsupported(result: Any) -> bool:
    return (
        isinstance(result, dict)
        and result.get("success") is False
        and "unsupported tool" in str(result.get("error", ""))
    )


async def configure_ios_device(
    bridge,
    device_name: str,
    commands: Any,
    save: bool = True,
    command_timeout_ms: int | float | None = None,
    *,
    poll_interval: float = POLL_INTERVAL_S,
) -> dict[str, Any]:
    lines = split_commands(commands)
    timeout_ms = max(
        1000,
        min(
            int(command_timeout_ms or DEFAULT_COMMAND_TIMEOUT_MS),
            MAX_COMMAND_TIMEOUT_MS,
        ),
    )

    async def session(request: dict) -> dict:
        return await bridge.call_tool(
            "iosSession", {"deviceName": device_name, "request": request}
        )

    prepared = await session({"op": "prepare"})
    if _unsupported(prepared):
        # Extension predates iosSession: fall back to the single call.
        return await bridge.call_tool(
            "configureIosDevice",
            {"deviceName": device_name, "commands": "\n".join(lines), "save": save},
        )
    if not isinstance(prepared, dict) or not prepared.get("success"):
        return (
            prepared
            if isinstance(prepared, dict)
            else {
                "success": False,
                "error": f"iosSession prepare failed: {prepared!r}",
            }
        )

    results: list[dict] = []
    start = 0
    while start < len(lines):
        sent = await session({"op": "send", "commands": lines, "start": start})
        if not isinstance(sent, dict) or not sent.get("success"):
            return (
                sent
                if isinstance(sent, dict)
                else {
                    "success": False,
                    "error": f"iosSession send failed: {sent!r}",
                }
            )
        results.extend(sent.get("results") or [])
        pending = sent.get("pending")
        if not pending:
            break

        # A slow command is still printing: wait for its prompt to return.
        entry: dict[str, Any] = {
            "index": pending.get("index"),
            "command": pending.get("command"),
            "output": "",
        }
        deadline = time.monotonic() + timeout_ms / 1000.0
        while True:
            await asyncio.sleep(poll_interval)
            read = await session({"op": "read", "pending": pending})
            if not isinstance(read, dict) or not read.get("success"):
                entry["error"] = str(
                    read.get("error") if isinstance(read, dict) else read
                )
                break
            entry["output"] = read.get("output", "")
            if read.get("done"):
                entry["prompt"] = read.get("prompt")
                if read.get("truncated"):
                    entry["truncated"] = True
                if read.get("rejected"):
                    entry["rejected"] = True
                break
            if time.monotonic() >= deadline:
                entry["timedOut"] = True
                await session({"op": "abort"})
                break
        results.append(entry)
        start = int(pending.get("index", start)) + 1

    finished = await session({"op": "finish", "save": bool(save)})
    return summarize(
        device_name, results, finished if isinstance(finished, dict) else None
    )
