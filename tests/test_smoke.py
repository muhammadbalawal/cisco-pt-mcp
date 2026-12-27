"""Offline smoke tests — run without Packet Tracer."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from pathlib import Path

import aiohttp
import mcp.types as mt
import pytest
import socketio

from mcp_server import (
    __version__,
    bridge,
    files,
    ios,
    lifecycle,
    pc,
    programs,
    server,
    slots,
    tools,
    trace,
    windows,
    wireless,
)

EXTENSION = Path(__file__).resolve().parent.parent / "extension" / "source"

EXPECTED_TOOLS = {
    "addDevice",
    "addModule",
    "addLink",
    "removeDevice",
    "removeLink",
    "configurePcIp",
    "configureIosDevice",
    "getNetwork",
    "getDeviceInfo",
    "getWorkspaceImage",
    "setSimulationMode",
    "getSimulationStatus",
    "stepSimulation",
    "sendPdu",
    "renameDevice",
    "moveDevice",
    "setPower",
    "getPduResults",
    "getCommandLog",
    "buildTopology",
    "runPcCommand",
    "connectWireless",
    "saveNetwork",
    "openNetwork",
    "explainPing",
    "addNote",
    "drawZone",
    "removeDrawings",
    "runDeviceCode",
    "setInternetAccess",
    "listWindows",
}


def test_tool_set_complete():
    names = {t["name"] for t in tools.TOOLS}
    assert names == EXPECTED_TOOLS
    assert tools.TOOLS_BY_NAME["addDevice"]["inputSchema"]["required"] == [
        "deviceName",
        "deviceModel",
        "x",
        "y",
    ]


def test_schemas_serializable():
    for t in tools.TOOLS:
        json.dumps(t["inputSchema"])
        props = t["inputSchema"].get("properties", {})
        for name, p in props.items():
            assert "type" in p, f"{t['name']}.{name} missing type"


def test_schemas_accepted_by_mcp_types():
    descriptors = [
        mt.Tool(
            name=t["name"], description=t["description"], inputSchema=t["inputSchema"]
        )
        for t in tools.TOOLS
    ]
    assert len(descriptors) == len(EXPECTED_TOOLS)


@pytest.mark.asyncio
async def test_bridge_lifecycle():
    b = bridge.PTBridge(host="127.0.0.1", port=17531)
    await b.start()
    assert not b.is_connected
    await b.stop()


@pytest.mark.asyncio
async def test_not_connected_errors_name_the_menu_item():
    b = bridge.PTBridge(host="127.0.0.1", port=17532)
    await b.start()
    menu_step = r"choose Packet Tracer MCP from the Extensions menu"
    try:
        with pytest.raises(RuntimeError, match=menu_step):
            await b.call_tool("addDevice", {"deviceName": "R1"})
        with pytest.raises(RuntimeError, match=menu_step):
            await b.wait_until_connected(timeout=0.01)
    finally:
        await b.stop()


def test_server_constructs():
    b = bridge.PTBridge(host="127.0.0.1", port=17533)
    s = server.build_server(b)
    assert s.name == "cisco-pt-mcp"


def test_normalize_tool_arguments_accepts_none_and_dict():
    assert server._normalize_tool_arguments(None) == {}
    args = {"deviceName": "R1"}
    assert server._normalize_tool_arguments(args) is args


def test_normalize_tool_arguments_rejects_non_object():
    with pytest.raises(server.MCPRequestError, match="JSON object"):
        server._normalize_tool_arguments(["not", "a", "dict"])


def test_image_result_returns_image_block_and_metadata():
    data = "iVBORw0KGgo="
    content = server._image_result(
        {
            "success": True,
            "format": "PNG",
            "mimeType": "image/png",
            "bytes": 8,
            "data": data,
        }
    )
    assert isinstance(content[0], mt.ImageContent)
    assert content[0].data == data
    assert content[0].mimeType == "image/png"
    meta = json.loads(content[1].text)
    assert meta == {
        "success": True,
        "format": "PNG",
        "mimeType": "image/png",
        "bytes": 8,
    }


def test_image_result_failure_is_text_only():
    content = server._image_result(
        {"success": False, "error": "unsupported tool: getWorkspaceImage"}
    )
    assert len(content) == 1
    assert isinstance(content[0], mt.TextContent)
    assert "unsupported tool" in content[0].text


def test_bridge_accepts_large_tool_results():
    b = bridge.PTBridge(host="127.0.0.1", port=17539)
    assert b._sio.eio.max_http_buffer_size >= 16 * 1024 * 1024


@pytest.mark.asyncio
async def test_bridge_rejects_malformed_tool_result_payload():
    b = bridge.PTBridge(host="127.0.0.1", port=17534)
    future = asyncio.get_running_loop().create_future()
    b._pending["tc-1"] = future

    await b._sio.handlers["/"]["tool_result"](
        "sid", {"tool_call_id": "tc-1", "result": "bad"}
    )

    with pytest.raises(
        bridge.PTBridgeProtocolError, match="'result' must be an object"
    ):
        await future


@pytest.mark.asyncio
async def test_bridge_rejects_missing_result_field():
    b = bridge.PTBridge(host="127.0.0.1", port=17535)
    future = asyncio.get_running_loop().create_future()
    b._pending["tc-2"] = future

    await b._sio.handlers["/"]["tool_result"]("sid", {"tool_call_id": "tc-2"})

    with pytest.raises(
        bridge.PTBridgeProtocolError, match="missing required field 'result'"
    ):
        await future


@pytest.mark.asyncio
async def test_bridge_decodes_string_result_payload():
    b = bridge.PTBridge(host="127.0.0.1", port=17536)
    future = asyncio.get_running_loop().create_future()
    b._pending["tc-3"] = future

    await b._sio.handlers["/"]["tool_result"](
        "sid",
        {
            "tool_call_id": "tc-3",
            "result": json.dumps({"success": True, "message": "ok"}),
        },
    )

    assert await future == {"success": True, "message": "ok"}


@pytest.mark.asyncio
async def test_bridge_decodes_double_encoded_result():
    b = bridge.PTBridge(host="127.0.0.1", port=17537)
    future = asyncio.get_running_loop().create_future()
    b._pending["tc-4"] = future

    await b._sio.handlers["/"]["tool_result"](
        "sid",
        {
            "tool_call_id": "tc-4",
            "result": json.dumps(json.dumps({"success": True})),
        },
    )

    assert await future == {"success": True}


@pytest.mark.asyncio
async def test_bridge_collapses_runcode_envelope():
    b = bridge.PTBridge(host="127.0.0.1", port=17538)
    future = asyncio.get_running_loop().create_future()
    b._pending["tc-5"] = future

    await b._sio.handlers["/"]["tool_result"](
        "sid",
        {
            "tool_call_id": "tc-5",
            "result": {
                "success": True,
                "result": {"deviceCount": 0},
                "code": "return getNetwork();",
            },
        },
    )

    assert await future == {"deviceCount": 0}


def test_slot_candidates():
    assert slots.slot_candidates(0) == ["0", "0/0"]
    assert slots.slot_candidates(1) == ["1", "0/1", "1/0"]
    assert slots.slot_candidates("2") == ["2", "0/2", "2/0"]
    assert slots.slot_candidates("0/0") == ["0/0"]
    assert slots.slot_candidates("0/1") == ["0/1"]
    assert slots.slot_candidates("weird-slot") == ["weird-slot"]


class _FakeBridge:
    """Records calls; handler returns the next result per tool name."""

    def __init__(self, handlers):
        self.calls = []
        self._handlers = handlers

    async def call_tool(self, name, args):
        self.calls.append((name, dict(args)))
        return self._handlers[name](args)


@pytest.mark.asyncio
async def test_add_module_retries_slot_paths():
    def handler(args):
        if args["slot"] == "0/1":
            return {"success": True, "message": "ok"}
        return {"success": False, "error": "nope"}

    b = _FakeBridge({"addModule": handler})
    res = await slots.call_add_module(
        b, {"deviceName": "R1", "slot": 1, "model": "WIC-2T"}
    )
    assert res["success"] is True
    assert res["slotUsed"] == "0/1"
    assert [a["slot"] for _, a in b.calls] == ["1", "0/1"]


@pytest.mark.asyncio
async def test_add_module_all_candidates_fail():
    b = _FakeBridge({"addModule": lambda args: {"success": False, "error": "nope"}})
    res = await slots.call_add_module(
        b, {"deviceName": "R1", "slot": 1, "model": "WIC-2T"}
    )
    assert res["success"] is False
    assert res["tried"] == ["1", "0/1", "1/0"]
    assert "0/1" in res["error"] and '"0/0"' in res["error"]
    assert "bays" not in res["error"]


@pytest.mark.asyncio
async def test_add_module_explicit_path_single_attempt():
    b = _FakeBridge({"addModule": lambda args: {"success": False, "error": "nope"}})
    res = await slots.call_add_module(
        b, {"deviceName": "R1", "slot": "0/2", "model": "WIC-2T"}
    )
    assert res["tried"] == ["0/2"]
    assert len(b.calls) == 1


@pytest.mark.asyncio
async def test_run_pc_command_polls_until_stable():
    done = "Pinging\r\nReply\r\n\r\nC:\\>"
    outputs = iter(["Pinging", "Pinging\r\nReply"])

    def read(_args):
        return {"success": True, "output": next(outputs, done), "prompt": "C:\\>"}

    b = _FakeBridge(
        {
            "startPcCommand": lambda _a: {"success": True, "baseline": 0},
            "readPcOutput": read,
        }
    )
    res = await pc.run_pc_command(
        b,
        "PC1",
        "ping 192.168.1.2",
        timeout_ms=5000,
        poll_interval=0.01,
        stable_window=0.03,
    )
    assert res == {"success": True, "output": done, "prompt": "C:\\>"}
    assert b.calls[0][0] == "startPcCommand"


@pytest.mark.asyncio
async def test_run_pc_command_times_out_on_growing_output():
    n = 0

    def read(_args):
        nonlocal n
        n += 1
        return {"success": True, "output": "x" * n, "prompt": "C:\\>"}

    b = _FakeBridge(
        {
            "startPcCommand": lambda _a: {"success": True, "baseline": 0},
            "readPcOutput": read,
        }
    )
    res = await pc.run_pc_command(
        b,
        "PC1",
        "ping -t 1.1.1.1",
        timeout_ms=150,
        poll_interval=0.01,
        stable_window=5.0,
    )
    assert res["success"] is True
    assert res["timedOut"] is True


@pytest.mark.asyncio
async def test_run_pc_command_start_failure():
    b = _FakeBridge(
        {
            "startPcCommand": lambda _a: {"success": False, "error": "no command line"},
        }
    )
    res = await pc.run_pc_command(b, "R1", "ping 1.1.1.1")
    assert res == {"success": False, "error": "no command line"}


@pytest.mark.asyncio
async def test_bridge_bind_conflict_raises_runtime_error(monkeypatch):
    monkeypatch.setattr(bridge, "BIND_WAIT_S", 1.0)
    b1 = bridge.PTBridge(host="127.0.0.1", port=17532)
    await b1.start()
    try:
        b2 = bridge.PTBridge(host="127.0.0.1", port=17532)
        with pytest.raises(RuntimeError, match=r"17532"):
            await b2.start()
    finally:
        await b1.stop()


@pytest.mark.asyncio
async def test_bridge_bind_waits_for_release(monkeypatch):
    monkeypatch.setattr(bridge, "BIND_WAIT_S", 5.0)
    b1 = bridge.PTBridge(host="127.0.0.1", port=17533)
    await b1.start()

    async def release_soon():
        await asyncio.sleep(0.5)
        await b1.stop()

    task = asyncio.create_task(release_soon())
    try:
        b2 = bridge.PTBridge(host="127.0.0.1", port=17533)
        await b2.start()  # must succeed inside the wait window
        await b2.stop()
    finally:
        await task


def test_package_version_matches_pyproject():
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    match = re.search(r'^version = "([^"]+)"$', pyproject.read_text(), re.MULTILINE)
    assert match is not None, "version not found in pyproject.toml"
    assert __version__ == match.group(1)


def test_registry_file_matches_the_package():
    root = Path(__file__).resolve().parent.parent
    entry = json.loads((root / "server.json").read_text())
    package = entry["packages"][0]
    assert entry["version"] == package["version"] == __version__
    assert package["identifier"] == "cisco-pt-mcp"
    assert f"<!-- mcp-name: {entry['name']} -->" in (root / "README.md").read_text()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process lookup")
def test_watchdog_finds_ancestors():
    if os.getppid() <= 1:
        pytest.skip("no ancestor to find")
    assert lifecycle.ancestor_pids()[0] == os.getppid()


# --- configureIosDevice (console session) ---------------------------------


class _IosBridge:
    """Fake bridge that plays back scripted iosSession replies."""

    def __init__(self, send_replies, reads=None, prepare=None):
        self.send_replies = list(send_replies)
        self.reads = list(reads or [])
        self.prepare = prepare or {"success": True, "prompt": "R1(config)#"}
        self.calls = []

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        if name != "iosSession":
            return {"success": True, "legacy": True, "args": args}
        op = args["request"]["op"]
        if op == "prepare":
            return self.prepare
        if op == "send":
            return self.send_replies.pop(0)
        if op == "read":
            return self.reads.pop(0)
        if op == "abort":
            return {"success": True}
        if op == "finish":
            return {"success": True, "saved": args["request"]["save"]}
        raise AssertionError(op)

    def ops(self):
        return [a["request"]["op"] for n, a in self.calls if n == "iosSession"]


def test_ios_split_commands():
    assert ios.split_commands("a\nb\r\nc") == ["a", "b", "c"]
    assert ios.split_commands(["a\nb", "c"]) == ["a", "b", "c"]
    assert ios.split_commands(None) == []


@pytest.mark.asyncio
async def test_ios_runs_and_saves():
    b = _IosBridge(
        [
            {
                "success": True,
                "pending": None,
                "results": [
                    {"index": 0, "command": "hostname R1", "output": ""},
                    {"index": 1, "command": "show clock", "output": "*0:1:2 UTC"},
                ],
            }
        ]
    )
    res = await ios.configure_ios_device(b, "R1", "hostname R1\nshow clock")
    assert res["success"] is True
    assert res["saved"] is True
    assert [r["command"] for r in res["results"]] == ["hostname R1", "show clock"]
    assert b.ops() == ["prepare", "send", "finish"]


@pytest.mark.asyncio
async def test_ios_reports_rejected_commands():
    b = _IosBridge(
        [
            {
                "success": True,
                "pending": None,
                "results": [
                    {
                        "index": 0,
                        "command": "ip adress 1.1.1.1",
                        "rejected": True,
                        "output": "% Invalid input detected at '^' marker.",
                    },
                    {"index": 1, "command": "no shutdown", "output": ""},
                ],
            }
        ]
    )
    res = await ios.configure_ios_device(
        b, "R1", "ip adress 1.1.1.1\nno shutdown", save=False
    )
    assert res["success"] is False
    assert "1 of 2" in res["error"]
    assert "The other commands were applied." in res["error"]
    assert res["saved"] is False
    assert len(res["results"]) == 2


def test_ios_error_when_no_command_was_applied():
    results = [{"command": "foo", "output": "% Invalid input", "rejected": True}]
    res = ios.summarize("R1", results, {"saved": True})
    assert "1 of 1" in res["error"]
    assert "applied" not in res["error"]


@pytest.mark.asyncio
async def test_ios_failed_read_is_reported_as_failure():
    pending = {"index": 0, "command": "ping 10.0.0.2"}
    b = _IosBridge(
        [{"success": True, "results": [], "pending": pending}],
        reads=[{"success": False, "error": "Device R1 not found"}],
    )
    res = await ios.configure_ios_device(
        b, "R1", "ping 10.0.0.2", save=False, poll_interval=0.01
    )
    assert res["success"] is False
    assert "could not be read" in res["error"]
    assert res["results"][0]["error"] == "Device R1 not found"


@pytest.mark.asyncio
async def test_ios_waits_for_slow_command_then_continues():
    pending = {
        "index": 0,
        "command": "ping 10.0.0.2",
        "sent": "do ping 10.0.0.2",
        "promptBefore": "R1(config)#",
    }
    b = _IosBridge(
        [
            {"success": True, "results": [], "pending": pending},
            {
                "success": True,
                "pending": None,
                "results": [
                    {"index": 1, "command": "show clock", "output": "*0:1:2 UTC"}
                ],
            },
        ],
        reads=[
            {"success": True, "done": False, "output": "Sending 5"},
            {
                "success": True,
                "done": True,
                "output": "Success rate is 100 percent (5/5)",
                "prompt": "R1(config)#",
            },
        ],
    )
    res = await ios.configure_ios_device(
        b, "R1", "ping 10.0.0.2\nshow clock", save=False, poll_interval=0.01
    )
    assert res["success"] is True
    assert "100 percent" in res["results"][0]["output"]
    assert res["results"][1]["command"] == "show clock"
    assert b.ops() == ["prepare", "send", "read", "read", "send", "finish"]
    # The second send resumes after the slow command.
    sends = [a["request"] for n, a in b.calls if a["request"]["op"] == "send"]
    assert [s["start"] for s in sends] == [0, 1]
    # The read passes the pending marker back unchanged.
    reads = [a["request"] for n, a in b.calls if a["request"]["op"] == "read"]
    assert reads[0]["pending"] == pending


@pytest.mark.asyncio
async def test_ios_stops_a_command_that_never_finishes():
    pending = {
        "index": 0,
        "command": "ping 9.9.9.9",
        "sent": "do ping 9.9.9.9",
        "promptBefore": "R1(config)#",
    }
    b = _IosBridge(
        [{"success": True, "results": [], "pending": pending}],
        reads=[{"success": True, "done": False, "output": "."}] * 50,
    )
    res = await ios.configure_ios_device(
        b, "R1", "ping 9.9.9.9", save=False, command_timeout_ms=1000, poll_interval=0.2
    )
    assert res["success"] is False
    assert res["results"][0]["timedOut"] is True
    assert "abort" in b.ops()
    assert b.ops()[-1] == "finish"


@pytest.mark.asyncio
async def test_ios_prepare_failure_is_returned():
    b = _IosBridge([], prepare={"success": False, "error": "Device R9 not found"})
    res = await ios.configure_ios_device(b, "R9", "show clock")
    assert res == {"success": False, "error": "Device R9 not found"}
    assert b.ops() == ["prepare"]


@pytest.mark.asyncio
async def test_ios_waits_for_a_device_that_is_starting_up():
    b = _IosBridge([{"success": True, "pending": None, "results": []}])
    states = [{"success": False, "booting": True, "error": "starting"}] * 2
    states.append({"success": True, "prompt": "ciscoasa(config)#"})
    original = b.call_tool

    async def call_tool(name, args):
        if args["request"]["op"] == "prepare":
            b.prepare = states.pop(0)
        return await original(name, args)

    b.call_tool = call_tool
    res = await ios.configure_ios_device(b, "FW1", "hostname FW1", poll_interval=0.01)
    assert res["success"] is True
    assert b.ops() == ["prepare", "prepare", "prepare", "send", "finish"]


@pytest.mark.asyncio
async def test_ios_falls_back_for_older_extensions():
    b = _IosBridge(
        [], prepare={"success": False, "error": "unsupported tool: iosSession"}
    )
    res = await ios.configure_ios_device(b, "R1", "hostname R1", save=False)
    assert res["legacy"] is True
    name, args = b.calls[-1]
    assert name == "configureIosDevice"
    assert args == {"deviceName": "R1", "commands": "hostname R1", "save": False}


def test_every_bridge_tool_is_known_to_the_extension():
    text = (EXTENSION / "interface" / "interface.js").read_text()
    table = text.split("var TOOL_ARGS = {", 1)[1].split("};", 1)[0]
    known = set(re.findall(r"^\s*(\w+):", table, re.MULTILINE))
    python_only = {
        "runPcCommand",
        "connectWireless",
        "explainPing",
        "runDeviceCode",
        "listWindows",
    }
    assert set(tools.TOOLS_BY_NAME) - python_only <= known


def test_every_device_model_is_known_to_the_extension():
    text = (EXTENSION / "devices.js").read_text()
    known = set(re.findall(r'^\s*"?([^":\n]+)"?:\s*\d+', text, re.MULTILINE))
    assert set(tools.DEVICE_MODELS) <= known
    assert len(tools.DEVICE_MODELS) == len(set(tools.DEVICE_MODELS))


@pytest.mark.parametrize(
    "port",
    [
        "Internet",
        "Ethernet 1",
        "GigabitEthernet 4",
        "Port 0",
        "Modem4",
        "Coaxial7",
        "Management1/1",
        "GigabitEthernet1/0/24",
        "Switch",
        "PC",
    ],
)
def test_ports_of_the_newer_models_are_accepted(port):
    assert re.match(tools.INTERFACE_PATTERN, port)


def _wireless_read(**changes):
    base = {
        "success": True,
        "associated": False,
        "accessPoint": None,
        "interface": "Wireless0",
        "accessPoints": [{"name": "AP1", "ssid": "Default", "open": True}],
    }
    return {**base, **changes}


async def _connect(reads, start=None):
    reads = iter(reads)
    last = {}

    def read(_args):
        last.update(next(reads, last))
        return dict(last)

    b = _FakeBridge(
        {
            "startWireless": lambda _a: (
                start or {"success": True, "cardInstalled": True}
            ),
            "readWireless": read,
        }
    )
    res = await wireless.connect_wireless(b, "LT1", timeout=0.1, poll_interval=0.01)
    return res, b


@pytest.mark.asyncio
async def test_connect_wireless_waits_until_joined():
    res, b = await _connect(
        [_wireless_read(), _wireless_read(associated=True, accessPoint="AP1")]
    )
    assert res["success"] is True
    assert res["accessPoint"] == "AP1"
    assert res["cardInstalled"] is True
    assert [n for n, _ in b.calls] == ["startWireless", "readWireless", "readWireless"]


@pytest.mark.asyncio
async def test_connect_wireless_without_access_point_fails_at_once():
    res, b = await _connect([_wireless_read(accessPoints=[])])
    assert res["success"] is False
    assert "AccessPoint-PT" in res["error"]
    assert len(b.calls) == 2


@pytest.mark.asyncio
async def test_connect_wireless_explains_a_network_it_cannot_join():
    locked = [{"name": "AP1", "ssid": "Office", "open": False}]
    res, _ = await _connect([_wireless_read(accessPoints=locked)])
    assert res["success"] is False
    assert "Office" in res["error"]
    assert "password" in res["error"]


@pytest.mark.asyncio
async def test_connect_wireless_start_failure_is_returned():
    failure = {"success": False, "error": "LT1 is cabled"}
    res, b = await _connect([], start=failure)
    assert res == failure
    assert len(b.calls) == 1


@pytest.mark.asyncio
async def test_file_tools_send_a_full_path():
    b = _FakeBridge({"saveNetwork": lambda a: {"success": True, "path": a["path"]}})
    res = await files.call_file_tool(b, "saveNetwork", {"path": "~/lab3"})
    assert res["path"] == (Path.home() / "lab3.pkt").as_posix()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["", "lab3.pkt", "~/exam.pka", "~/lab.PKZ", None])
async def test_file_tools_reject_bad_paths(path):
    b = _FakeBridge({})
    res = await files.call_file_tool(b, "openNetwork", {"path": path})
    assert res["success"] is False
    assert b.calls == []


def test_old_extension_error_says_how_to_update():
    res = server._explain_old_extension(
        {"success": False, "error": "unsupported tool: saveNetwork"}
    )
    assert "cisco-pt-mcp.pts" in res["error"]
    other = {"success": False, "error": "Device R1 not found"}
    assert server._explain_old_extension(other) == other


def _hop(device, status, *reasons, protocol="ICMP"):
    return {
        "device": device,
        "protocol": protocol,
        "status": status,
        "reasons": list(reasons),
    }


class _TraceBridge:
    def __init__(self, *runs):
        self.runs = list(runs)
        self.ops = []

    async def call_tool(self, name, args):
        request = args["request"]
        self.ops.append(request["op"])
        if request["op"] == "start":
            self.steps = list(self.runs.pop(0))
            return {"success": True, "wasSimulation": False}
        if request["op"] == "resend":
            self.steps = list(self.runs.pop(0))
        if request["op"] == "step":
            hops = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
            return {"success": True, "hops": hops}
        return {"success": True}


PING_OK = [
    _hop("PC1", "sent"),
    _hop("PC2", "accepted"),
    _hop("PC1", "accepted"),
]


@pytest.mark.asyncio
async def test_explain_ping_reachable():
    b = _TraceBridge([PING_OK[:1], PING_OK])
    res = await trace.explain_ping(b, "PC1", "PC2", poll_interval=0)
    assert res["success"] is True
    assert res["reachable"] is True
    assert b.ops == ["start", "step", "step", "finish"]


@pytest.mark.asyncio
async def test_explain_ping_says_where_and_why_it_stopped():
    blocked = [
        _hop("PC1", "sent"),
        _hop("R1", "dropped", "Looks up.", "ACL denies it."),
    ]
    b = _TraceBridge([blocked])
    res = await trace.explain_ping(b, "PC1", "PC2", poll_interval=0)
    assert res["success"] is True
    assert res["reachable"] is False
    assert res["stoppedAt"] == "R1"
    assert res["why"] == ["Looks up.", "ACL denies it."]
    assert b.ops == ["start", "step", "finish"]


@pytest.mark.asyncio
async def test_explain_ping_retries_a_first_ping_lost_to_arp():
    lost = [_hop("PC1", "sent"), _hop("R1", "dropped", "No ARP entry.")]
    b = _TraceBridge([lost], [PING_OK])
    res = await trace.explain_ping(b, "PC1", "PC2", poll_interval=0, resend_pause=0)
    assert res["reachable"] is True
    assert b.ops == ["start", "step", "pause", "resend", "step", "finish"]


@pytest.mark.asyncio
async def test_explain_ping_times_out_and_still_finishes():
    waiting = [_hop("PC1", "buffered", "Waiting for ARP.")]
    b = _TraceBridge([waiting])
    res = await trace.explain_ping(b, "PC1", "PC2", timeout=0.05, poll_interval=0.01)
    assert res["reachable"] is False
    assert res["stoppedAt"] == "PC1"
    assert res["why"] == ["Waiting for ARP."]
    assert b.ops[-1] == "finish"


@pytest.mark.asyncio
async def test_explain_ping_does_not_blame_arp_broadcasts():
    first = [_hop("PC3", "dropped", "Not for me.", protocol="ARP")]
    b = _TraceBridge([first, first + PING_OK])
    res = await trace.explain_ping(b, "PC1", "PC2", poll_interval=0)
    assert res["reachable"] is True


class _ProgramBridge:
    def __init__(self, output="", run=None, started=False):
        self.output, self.run, self.started = output, run, started
        self.ops, self.timeouts = [], []

    async def call_tool(self, name, args, timeout=None):
        op = args["request"]["op"]
        self.ops.append(op)
        self.timeouts.append(timeout)
        if op == "prepare":
            return {
                "success": True,
                "project": "Light (JavaScript)",
                "language": "JavaScript",
                "started": self.started,
            }
        if op == "run":
            if isinstance(self.run, Exception):
                raise self.run
            return self.run or {"success": True, "since": 0}
        return {"success": True, "output": self.output}


@pytest.mark.asyncio
async def test_device_code_returns_what_it_printed():
    b = _ProgramBridge("hi\n")
    res = await programs.run_device_code(b, "L1", "setState(2)", settle=0)
    assert res["success"] is True
    assert res["output"] == "hi"
    assert res["language"] == "JavaScript"
    assert b.ops == ["prepare", "run", "read"]


@pytest.mark.asyncio
async def test_device_code_error_is_a_failure():
    b = _ProgramBridge("Light (JavaScript) error:\nUnknown identifier: print\n")
    res = await programs.run_device_code(b, "L1", "print(1)", settle=0)
    assert res["success"] is False
    assert "Unknown identifier: print" in res["error"]


@pytest.mark.asyncio
async def test_real_network_code_waits_for_the_popup():
    b = _ProgramBridge(run=RuntimeError("Tool 'deviceProgram' timed out after 180s"))
    code = "s = RealHTTPServer()\ns.start(8080)"
    res = await programs.run_device_code(b, "L1", code, settle=0)
    assert b.timeouts[1] == programs.POPUP_TIMEOUT_S
    assert res["success"] is False
    assert "Yes" in res["error"]


@pytest.mark.asyncio
async def test_device_web_server_reports_where_to_open_it():
    b = _ProgramBridge()
    code = "var s = new RealHTTPServer();\ns.start(8080);"
    res = await programs.run_device_code(b, "L1", code, settle=0)
    assert res["urls"][0] == "http://localhost:8080/"


async def _fake_window(port, name, silent=False):
    client = socketio.AsyncClient()

    @client.on("tool_call")
    async def on_call(data):
        if silent:
            return
        await client.emit(
            "tool_result",
            {
                "tool_call_id": data["tool_call_id"],
                "result": {
                    "success": True,
                    "from": name,
                    "result": {"devices": [{"name": name}], "deviceCount": 1},
                },
            },
        )

    await client.connect(f"http://127.0.0.1:{port}", transports=["websocket"])
    return client


@pytest.mark.asyncio
async def test_two_windows_are_told_apart():
    b = bridge.PTBridge(port=17541)
    await b.start()
    first = await _fake_window(17541, "A")
    assert (await b.call_tool("getNetwork", {}))["from"] == "A"
    second = await _fake_window(17541, "B")
    try:
        assert b.windows == [1, 2]
        with pytest.raises(RuntimeError, match="listWindows"):
            await b.call_tool("getNetwork", {})
        with bridge.use_window(1):
            assert (await b.call_tool("getNetwork", {}))["from"] == "A"
        with bridge.use_window(2):
            assert (await b.call_tool("getNetwork", {}))["from"] == "B"
        with bridge.use_window(3), pytest.raises(RuntimeError, match="window 3"):
            await b.call_tool("getNetwork", {})
        await second.disconnect()
        for _ in range(50):
            if b.windows == [1]:
                break
            await asyncio.sleep(0.02)
        assert (await b.call_tool("getNetwork", {}))["from"] == "A"
    finally:
        await first.disconnect()
        await b.stop()


@pytest.mark.asyncio
async def test_one_window_closing_leaves_calls_to_the_other_alone():
    b = bridge.PTBridge(port=17542, tool_timeout=5)
    await b.start()
    slow = await _fake_window(17542, "A", silent=True)
    other = await _fake_window(17542, "B", silent=True)

    async def call(window):
        with bridge.use_window(window):
            return await b.call_tool("getNetwork", {})

    calls = [asyncio.create_task(call(1)), asyncio.create_task(call(2))]
    await asyncio.sleep(0.1)
    await other.disconnect()
    with pytest.raises(RuntimeError, match="disconnected"):
        await calls[1]
    assert not calls[0].done()
    calls[0].cancel()
    await slow.disconnect()
    await b.stop()


@pytest.mark.asyncio
async def test_list_windows_drops_one_that_does_not_answer():
    b = bridge.PTBridge(port=17543)
    await b.start()
    good = await _fake_window(17543, "A")
    dead = await _fake_window(17543, "B", silent=True)
    try:
        res = await windows.list_windows(b, timeout=0.3)
        assert res["windows"] == [{"window": 1, "deviceCount": 1, "devices": ["A"]}]
        assert b.windows == [1]
    finally:
        await good.disconnect()
        await dead.disconnect()
        await b.stop()


def test_every_tool_accepts_a_window():
    for tool in server.tool_descriptors():
        if tool.name != "listWindows":
            assert "window" in tool.inputSchema["properties"], tool.name
            assert "window" not in tool.inputSchema.get("required", [])


QT_AGENT = "Mozilla/5.0 QtWebEngine/6.8.7 Chrome/130.0.0.0 Safari/537.36"
CHROME_AGENT = "Mozilla/5.0 Chrome/130.0.0.0 Safari/537.36"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("origin", "agent", "allowed"),
    [
        ("pt-sm:", QT_AGENT, True),
        ("null", QT_AGENT, True),
        ("https://evil.example", CHROME_AGENT, False),
        ("https://evil.example", QT_AGENT, False),
        ("null", CHROME_AGENT, False),
        ("file://", CHROME_AGENT, False),
    ],
)
async def test_only_packet_tracer_can_connect(origin, agent, allowed):
    b = bridge.PTBridge(port=17544)
    await b.start()
    client = socketio.AsyncClient(reconnection=False)
    try:
        try:
            await client.connect(
                "http://127.0.0.1:17544",
                headers={"Origin": origin, "User-Agent": agent},
                transports=["websocket"],
            )
        except socketio.exceptions.ConnectionError:
            pass
        assert b.is_connected is allowed
    finally:
        await client.disconnect()
        await b.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [{}, {"Origin": "null", "User-Agent": QT_AGENT}])
async def test_only_websocket_connections_are_accepted(headers):
    b = bridge.PTBridge(port=17545)
    await b.start()
    url = "http://127.0.0.1:17545/socket.io/?EIO=4&transport=polling"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers) as response:
                assert response.status == 400
    finally:
        await b.stop()


@pytest.mark.parametrize(
    "path",
    [
        "\\\\evil.example\\share\\lab.pkt",
        "//evil.example/share/lab.pkt",
        "/\\evil.example\\share\\lab.pkt",
        "\\\\?\\UNC\\evil.example\\share\\lab.pkt",
    ],
)
def test_network_share_paths_are_refused(path):
    with pytest.raises(ValueError, match="network share"):
        files.resolve_pkt_path(path)
