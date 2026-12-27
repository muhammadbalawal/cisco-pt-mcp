"""Socket.IO bridge to the Packet Tracer extension.

Listens on ``127.0.0.1:7531`` for the cisco-pt-mcp extension to
connect. Translates ``call_tool(name, args)`` into a ``tool_call`` event,
awaits the matching ``tool_result`` (correlated by ``tool_call_id``), and
returns the raw result dict to the MCP server.

Wire protocol:

* server -> extension
    - ``tool_call``  ``{tool_call_id, tool_name, tool_input}``

* extension -> server
    - ``tool_result``  ``{tool_call_id, tool_name, tool_input, result}``

Loopback only. Several extensions can be connected at once; each gets a
window number.
"""

from __future__ import annotations

import asyncio
import errno
import itertools
import json
import logging
import os
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import socketio
from aiohttp import web

log = logging.getLogger(__name__)


class PTBridgeProtocolError(RuntimeError):
    """Raised when the Packet Tracer extension violates the bridge protocol."""


# Loopback only — both ends are local.
BRIDGE_HOST = "127.0.0.1"
# The PT extension always dials 7531; CISCO_PT_MCP_PORT exists for tests.
BRIDGE_PORT = int(os.environ.get("CISCO_PT_MCP_PORT", "7531"))

# When a stale instance still holds the port, give it this long to exit
# before failing startup (e.g. the old uv-spawned process is mid-exit).
BIND_WAIT_S = float(os.environ.get("CISCO_PT_MCP_BIND_WAIT", "10"))

_EADDRINUSE = {errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", 10048)}

# Bumped via env when long IOS command bursts exceed the default.
TOOL_TIMEOUT_S = float(os.environ.get("CISCO_PT_MCP_TOOL_TIMEOUT", "60"))

# Largest tool_result the extension may send. engineio's 1 MB default is
# too small for base64 workspace images of large topologies.
MAX_MESSAGE_BYTES = 16 * 1024 * 1024

# Loading the extension is not enough: it only connects once its window is open.
CONNECT_HINT = (
    "Open Packet Tracer, then choose Packet Tracer MCP from the Extensions menu "
    "to open the bridge window."
)


_window: ContextVar[int | None] = ContextVar("window", default=None)


@contextmanager
def use_window(window: int | None) -> Iterator[None]:
    token = _window.set(window)
    try:
        yield
    finally:
        _window.reset(token)


def _is_packet_tracer(environ: Mapping[str, Any]) -> bool:
    origin = environ.get("HTTP_ORIGIN")
    if not origin:
        return True
    if origin.lower().startswith(("http:", "https:")):
        return False
    return "QtWebEngine" in environ.get("HTTP_USER_AGENT", "")


class PTBridge:
    """Async Socket.IO server that proxies MCP tool calls to the PT extension."""

    def __init__(
        self,
        host: str = BRIDGE_HOST,
        port: int = BRIDGE_PORT,
        tool_timeout: float = TOOL_TIMEOUT_S,
    ) -> None:
        self.host = host
        self.port = port
        self.tool_timeout = tool_timeout

        self._sio = socketio.AsyncServer(
            async_mode="aiohttp",
            cors_allowed_origins="*",
            logger=False,
            engineio_logger=False,
            max_http_buffer_size=MAX_MESSAGE_BYTES,
            transports=["websocket"],
        )
        self._app = web.Application()
        self._sio.attach(self._app)

        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None

        self._sids: dict[int, str] = {}
        self._connected = asyncio.Event()
        self._pending: dict[str, asyncio.Future[dict]] = {}
        self._owners: dict[str, str] = {}

        self._register_handlers()

    async def start(self) -> None:
        self._runner = web.AppRunner(self._app)
        await self._runner.setup()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + BIND_WAIT_S
        try:
            while True:
                self._site = web.TCPSite(self._runner, self.host, self.port)
                try:
                    await self._site.start()
                    break
                except OSError as exc:
                    self._site = None
                    if exc.errno not in _EADDRINUSE:
                        raise
                    if loop.time() >= deadline:
                        log.error(
                            "cannot bind 127.0.0.1:%d because the address is "
                            "already in use. An older cisco-pt-mcp instance is "
                            "probably still running",
                            self.port,
                        )
                        raise RuntimeError(
                            f"Cannot bind 127.0.0.1:{self.port} because the address "
                            f"is already in use. An older cisco-pt-mcp instance "
                            f"is probably still running; please terminate it "
                            f"(or wait {BIND_WAIT_S:.0f}s for it to exit) and "
                            f"start again."
                        ) from exc
                    log.warning(
                        "port %d busy, retrying (%.1fs left)",
                        self.port,
                        deadline - loop.time(),
                    )
                    await asyncio.sleep(0.5)
        except BaseException:
            await self._runner.cleanup()
            self._runner = None
            raise
        log.info("PT bridge listening on http://%s:%d", self.host, self.port)

    async def stop(self) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(RuntimeError("bridge stopped"))
        self._pending.clear()
        if self._site is not None:
            await self._site.stop()
            self._site = None
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    def _register_handlers(self) -> None:
        sio = self._sio

        @sio.event
        async def connect(sid: str, environ: dict, auth: Any = None) -> bool | None:
            if not _is_packet_tracer(environ):
                log.warning(
                    "refused a connection from %r: not Packet Tracer",
                    environ.get("HTTP_ORIGIN"),
                )
                return False
            log.info("PT extension connected sid=%s", sid)
            window = next(n for n in itertools.count(1) if n not in self._sids)
            self._sids[window] = sid
            self._connected.set()

        @sio.event
        async def disconnect(sid: str) -> None:
            log.info("PT extension disconnected sid=%s", sid)
            self._sids = {n: s for n, s in self._sids.items() if s != sid}
            if not self._sids:
                self._connected.clear()
            for tcid, fut in list(self._pending.items()):
                if self._owners.get(tcid) != sid:
                    continue
                if not fut.done():
                    fut.set_exception(
                        RuntimeError("PT extension disconnected mid-call")
                    )
                self._pending.pop(tcid, None)

        @sio.on("tool_result")
        async def on_tool_result(_sid: str, data: dict[str, Any] | None) -> None:
            if not isinstance(data, Mapping):
                log.warning("tool_result must be an object: %r", data)
                return

            tcid = data.get("tool_call_id")
            if not isinstance(tcid, str) or not tcid:
                log.warning("tool_result missing tool_call_id: %r", data)
                return

            fut = self._pending.pop(tcid, None)
            if fut is None or fut.done():
                return

            if data.get("tool_name") is not None and not isinstance(
                data.get("tool_name"), str
            ):
                fut.set_exception(
                    PTBridgeProtocolError(
                        "tool_result field 'tool_name' must be a string when present"
                    )
                )
                return

            tool_input = data.get("tool_input")
            if tool_input is not None and not isinstance(tool_input, Mapping):
                fut.set_exception(
                    PTBridgeProtocolError(
                        "tool_result field 'tool_input' must be an object when present"
                    )
                )
                return

            if "result" not in data:
                fut.set_exception(
                    PTBridgeProtocolError("tool_result missing required field 'result'")
                )
                return

            result = data.get("result")

            # PT's $se bridge can deliver the runCode return as a JSON
            # string (sometimes double-encoded) instead of an object —
            # peel string layers until a real value comes out.
            for _ in range(4):
                if not isinstance(result, str):
                    break
                try:
                    result = json.loads(result)
                except (json.JSONDecodeError, TypeError):
                    break

            # An un-unwrapped runCode envelope {success, result, code} —
            # collapse it to the userfunctions payload.
            if isinstance(result, dict) and {"success", "result", "code"} <= set(
                result
            ):
                result = result["result"]

            if not isinstance(result, Mapping):
                fut.set_exception(
                    PTBridgeProtocolError(
                        "tool_result field 'result' must be an object"
                    )
                )
                return

            fut.set_result(dict(result))

    @property
    def is_connected(self) -> bool:
        return bool(self._sids)

    @property
    def windows(self) -> list[int]:
        return sorted(self._sids)

    async def drop_window(self, window: int) -> None:
        sid = self._sids.pop(window, None)
        if sid is not None:
            await self._sio.disconnect(sid)

    def _target_sid(self) -> str:
        if not self._sids:
            raise RuntimeError(f"Packet Tracer is not connected. {CONNECT_HINT}")
        window = _window.get()
        if window is None:
            if len(self._sids) > 1:
                raise RuntimeError(
                    f"{len(self._sids)} Packet Tracers are open. Call listWindows, "
                    "then pass window to say which one to use."
                )
            return next(iter(self._sids.values()))
        if window not in self._sids:
            raise RuntimeError(
                f"There is no window {window}. Open windows: {self.windows}."
            )
        return self._sids[window]

    async def wait_until_connected(self, timeout: float | None = None) -> None:
        if self.is_connected:
            return
        try:
            await asyncio.wait_for(self._connected.wait(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            raise RuntimeError(
                f"Packet Tracer did not connect within {timeout:.0f}s. {CONNECT_HINT}"
            ) from exc

    async def call_tool(
        self,
        tool_name: str,
        tool_input: dict[str, Any],
        timeout: float | None = None,
    ) -> dict:
        """Send tool_call, await tool_result, return its ``result`` payload."""
        sid = self._target_sid()
        tcid = uuid.uuid4().hex
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict] = loop.create_future()
        self._pending[tcid] = fut
        self._owners[tcid] = sid

        await self._sio.emit(
            "tool_call",
            {"tool_call_id": tcid, "tool_name": tool_name, "tool_input": tool_input},
            to=sid,
        )

        limit = timeout or self.tool_timeout
        try:
            return await asyncio.wait_for(fut, timeout=limit)
        except asyncio.TimeoutError as exc:
            self._pending.pop(tcid, None)
            raise RuntimeError(
                f"Tool '{tool_name}' timed out after {limit:.0f}s "
                f"waiting for the Packet Tracer extension"
            ) from exc
        finally:
            self._owners.pop(tcid, None)
