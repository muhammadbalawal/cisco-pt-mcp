"""Live end-to-end check against a running Packet Tracer instance.

Not part of the pytest suite (filename intentionally does not match
``test_*.py``). Drives the real path — PTBridge socket.io -> PT extension ->
Packet Tracer API — without needing an MCP client.

Usage:
    1. Close MCP clients using cisco-pt-mcp (the bridge port 7531 must be free).
    2. Open Packet Tracer with an empty workspace.
    3. In PT: Extensions -> Packet Tracer MCP (opens the bridge window).
    4. Run:  python tests/e2e_live.py [--cleanup]

The link-state step saves workspace screenshots (up, down, pc2-off) to
tests/.live/ so they can be looked at afterwards.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import struct
import time
from pathlib import Path

from mcp_server.bridge import PTBridge
from mcp_server.ios import configure_ios_device

DEVICE_NAMES = ["SW1", "PC1", "PC2", "R1", "R2"]
LIVE_DIR = Path(__file__).resolve().parent / ".live"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
failed = 0


def show(title: str, result: dict) -> None:
    global failed
    ok = isinstance(result, dict) and result.get("success", True) is not False
    if not ok:
        failed += 1
    print(
        f"[{'ok ' if ok else 'ERR'}] {title}: {json.dumps(result, default=str)[:600]}"
    )


async def call(bridge: PTBridge, tool: str, args: dict) -> dict:
    result = await bridge.call_tool(tool, args)
    show(tool, result)
    return result


def port_names(result: dict, prefix: str) -> list[str]:
    """Interface names starting with `prefix`, free (not in_use) first."""
    dev = (result or {}).get("result", {}).get("device", {})
    ifaces = dev.get("interfaces", [])
    names = [i["name"] for i in ifaces if i["name"].startswith(prefix)]
    free = [
        i["name"]
        for i in ifaces
        if i["name"].startswith(prefix) and not i.get("in_use")
    ]
    return free or names


def check(ok: bool, title: str, detail: object = "") -> None:
    global failed
    if not ok:
        failed += 1
    print(f"[{'ok ' if ok else 'ERR'}] {title} {detail}")


def find_iface(net: dict, device: str, iface: str) -> dict | None:
    for dev in net.get("result", {}).get("devices", []):
        if dev["name"] == device:
            for i in dev["interfaces"]:
                if i["name"] == iface:
                    return i
    return None


def find_conn(net: dict, a: str, b: str) -> dict | None:
    for c in net.get("result", {}).get("connections", []):
        if {c["from"], c["to"]} == {a, b}:
            return c
    return None


def link_summary(net: dict, ends: list[tuple[str, str]]) -> dict:
    out = {}
    for dev, iface in ends:
        i = find_iface(net, dev, iface) or {}
        out[f"{dev} {iface}"] = {k: i.get(k) for k in ("light", "portUp", "protocolUp")}
    conn = find_conn(net, ends[0][0], ends[1][0]) or {}
    out["connection up"] = conn.get("up")
    return out


async def wait_for_link(
    bridge: PTBridge, ends: list[tuple[str, str]], want_up: bool, timeout_s: float = 90
) -> dict:
    """Poll getNetwork until both ends match want_up (lights included)."""
    want_light = "green" if want_up else "off"
    deadline = time.monotonic() + timeout_s
    while True:
        net = await bridge.call_tool("getNetwork", {})
        summary = link_summary(net, ends)
        ends_ok = all(
            s["portUp"] is want_up
            and s["protocolUp"] is want_up
            and s["light"] == want_light
            for k, s in summary.items()
            if k != "connection up"
        )
        if ends_ok and summary["connection up"] is want_up:
            return summary
        if time.monotonic() >= deadline:
            return summary
        await asyncio.sleep(2)


async def screenshot(bridge: PTBridge, name: str) -> bytes:
    """Capture the workspace to tests/.live/<name>.png and sanity-check it."""
    result = await bridge.call_tool("getWorkspaceImage", {"format": "PNG"})
    if "unsupported tool" in str(result.get("error", "")):
        # interface.js in PT predates getWorkspaceImage; reach it via devCall.
        result = await bridge.call_tool(
            "devCall", {"name": "getWorkspaceImage", "args": ["PNG"]}
        )
    data = result.get("data")
    if not result.get("success") or not isinstance(data, str):
        check(False, f"screenshot {name}", result)
        return b""
    png = base64.b64decode(data)
    LIVE_DIR.mkdir(exist_ok=True)
    path = LIVE_DIR / f"{name}.png"
    path.write_bytes(png)
    width, height = struct.unpack(">II", png[16:24]) if len(png) >= 24 else (0, 0)
    check(
        png.startswith(PNG_SIGNATURE) and width > 0 and height > 0,
        f"screenshot {name}",
        f"{width}x{height}, {len(png)} bytes -> {path}",
    )
    return png


async def link_state_and_screenshots(bridge: PTBridge) -> None:
    """Bring R1-SW1 up, break it with shutdown, check link state + images."""
    print("\n-- link state + screenshots --")
    r1_sw1 = [("R1", "GigabitEthernet0/0"), ("SW1", "GigabitEthernet0/1")]
    await call(
        bridge,
        "addLink",
        {
            "device1Name": "R1",
            "device1Interface": "GigabitEthernet0/0",
            "device2Name": "SW1",
            "device2Interface": "GigabitEthernet0/1",
            "linkType": "auto",
        },
    )

    net = await bridge.call_tool("getNetwork", {})
    probe = find_iface(net, "R1", "GigabitEthernet0/0") or {}
    if "light" not in probe:
        check(False, "getNetwork has no link state; devReload or update the extension")
        return

    res = await configure_ios_device(
        bridge,
        device_name="R1",
        commands="interface GigabitEthernet0/0\nno shutdown",
        save=False,
    )
    check(res.get("success") is True, "R1 Gi0/0 no shutdown")
    up = await wait_for_link(bridge, r1_sw1, want_up=True)
    check(
        up["connection up"] is True
        and all(v["light"] == "green" for k, v in up.items() if k != "connection up"),
        "R1-SW1 up and green",
        json.dumps(up),
    )
    up_png = await screenshot(bridge, "up")

    res = await configure_ios_device(
        bridge,
        device_name="R1",
        commands="interface GigabitEthernet0/0\nshutdown",
        save=False,
    )
    check(res.get("success") is True, "R1 Gi0/0 shutdown")
    down = await wait_for_link(bridge, r1_sw1, want_up=False, timeout_s=30)
    check(
        down["connection up"] is False
        and down["R1 GigabitEthernet0/0"]["portUp"] is False
        and down["R1 GigabitEthernet0/0"]["protocolUp"] is False
        and down["SW1 GigabitEthernet0/1"]["portUp"] is False,
        "R1-SW1 reported down after shutdown",
        json.dumps(down),
    )
    down_png = await screenshot(bridge, "down")
    check(
        bool(up_png) and bool(down_png) and up_png != down_png,
        "up.png and down.png differ",
    )

    pc2_sw1 = [("PC2", "FastEthernet0"), ("SW1", "FastEthernet0/2")]
    await call(bridge, "setPower", {"deviceName": "PC2", "power": False})
    off = await wait_for_link(bridge, pc2_sw1, want_up=False, timeout_s=30)
    check(
        off["connection up"] is False and off["SW1 FastEthernet0/2"]["portUp"] is False,
        "PC2-SW1 reported down with PC2 powered off",
        json.dumps(off),
    )
    await screenshot(bridge, "pc2-off")
    await call(bridge, "setPower", {"deviceName": "PC2", "power": True})

    res = await configure_ios_device(
        bridge,
        device_name="R1",
        commands="interface GigabitEthernet0/0\nno shutdown",
        save=False,
    )
    restored = await wait_for_link(bridge, r1_sw1, want_up=True)
    check(
        restored["connection up"] is True,
        "R1-SW1 up again after no shutdown",
        json.dumps(restored),
    )


async def main() -> int:
    global failed
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--cleanup", action="store_true", help="remove the test devices at the end"
    )
    args = parser.parse_args()

    bridge = PTBridge()
    try:
        await bridge.start()
    except OSError as exc:
        print(f"cannot bind bridge port 7531: {exc}")
        print("close any MCP client already running cisco-pt-mcp and retry.")
        return 1

    print("bridge listening on :7531 — open PT -> Extensions -> Packet Tracer MCP")
    try:
        await bridge.wait_until_connected(timeout=300)
    except RuntimeError as exc:
        print(exc)
        await bridge.stop()
        return 1
    print("PT extension connected\n")

    try:
        await call(bridge, "getNetwork", {})

        # 1) buildTopology: devices + links + PC IP in one call.
        await call(
            bridge,
            "buildTopology",
            {
                "devices": [
                    {
                        "deviceName": "SW1",
                        "deviceModel": "2960-24TT",
                        "x": 300,
                        "y": 220,
                    },
                    {"deviceName": "PC1", "deviceModel": "PC-PT", "x": 120, "y": 340},
                    {"deviceName": "PC2", "deviceModel": "PC-PT", "x": 480, "y": 340},
                    {"deviceName": "R1", "deviceModel": "2911", "x": 300, "y": 80},
                    {"deviceName": "R2", "deviceModel": "2911", "x": 620, "y": 80},
                ],
                "links": [
                    {
                        "device1Name": "PC1",
                        "device1Interface": "FastEthernet0",
                        "device2Name": "SW1",
                        "device2Interface": "FastEthernet0/1",
                        "linkType": "auto",
                    },
                    {
                        "device1Name": "PC2",
                        "device1Interface": "FastEthernet0",
                        "device2Name": "SW1",
                        "device2Interface": "FastEthernet0/2",
                        "linkType": "straight",
                    },
                ],
                "pcConfigs": [
                    {
                        "deviceName": "PC1",
                        "ipaddress": "192.168.1.10",
                        "subnetMask": "255.255.255.0",
                        "defaultGateway": "192.168.1.1",
                    },
                ],
            },
        )

        # 2) console cable PC1 <-> R1. Console/RS232 ports are hidden from
        # getPortCount but createLink resolves them by name ("RS 232" on the
        # PC, "Console" on the router) — addLink also retries misspellings.
        console_link = await bridge.call_tool(
            "addLink",
            {
                "device1Name": "PC1",
                "device1Interface": "RS 232",
                "device2Name": "R1",
                "device2Interface": "Console",
                "linkType": "console",
            },
        )
        if console_link.get("success"):
            print(f"[ok ] console link: {console_link}")
        else:
            failed += 1
            print(f"[ERR] console link failed: {console_link}")

        # 2b) same console pair via a misspelled name — the hidden-name
        # fallback should still connect it (would be a duplicate cable, so
        # only run if step 2 failed and report instead of counting).
        if not console_link.get("success"):
            retry = await bridge.call_tool(
                "addLink",
                {
                    "device1Name": "PC1",
                    "device1Interface": "RS232",
                    "device2Name": "R1",
                    "device2Interface": "Console",
                    "linkType": "console",
                },
            )
            print(f"[..] console retry with 'RS232': {retry}")

        # 3) serial cable on ethernet ports — must FAIL with the new hint.
        print("-- deliberate failure: serial cable on copper ports --")
        bad = await bridge.call_tool(
            "addLink",
            {
                "device1Name": "R1",
                "device1Interface": "GigabitEthernet0/0",
                "device2Name": "R2",
                "device2Interface": "GigabitEthernet0/0",
                "linkType": "serial",
            },
        )
        if bad.get("success"):
            failed += 1
            print("[ERR] expected this link to fail but it succeeded")
        else:
            print(f"[ok ] addLink correctly rejected: {str(bad.get('error'))[:300]}")

        # 4) install WIC-2T on both routers, then a real serial link.
        for router in ("R1", "R2"):
            for slot in range(4):
                res = await call(
                    bridge,
                    "addModule",
                    {"deviceName": router, "slot": slot, "model": "WIC-2T"},
                )
                if res.get("success"):
                    break
            else:
                failed += 1
                print(f"[ERR] no WIC-2T slot accepted on {router}")

        r1 = await call(bridge, "getDeviceInfo", {"deviceName": "R1"})
        r2 = await call(bridge, "getDeviceInfo", {"deviceName": "R2"})
        r1_se, r2_se = port_names(r1, "Serial"), port_names(r2, "Serial")
        if r1_se and r2_se:
            await call(
                bridge,
                "addLink",
                {
                    "device1Name": "R1",
                    "device1Interface": r1_se[0],
                    "device2Name": "R2",
                    "device2Interface": r2_se[0],
                    "linkType": "serial",
                },
            )
        else:
            # No serial ports enumerated — either no module was installed or
            # the serial ports are hidden too. addLink retries hidden
            # Serial0/x/y names itself; without a module it must still fail,
            # but with the "install a module" hint.
            se = await bridge.call_tool(
                "addLink",
                {
                    "device1Name": "R1",
                    "device1Interface": "Serial0/0/0",
                    "device2Name": "R2",
                    "device2Interface": "Serial0/0/0",
                    "linkType": "serial",
                },
            )
            if se.get("success"):
                print(f"[ok ] serial link via hidden names: {se}")
            else:
                print(
                    f"[ok ] serial correctly needs a module: "
                    f"{str(se.get('error'))[:200]}"
                )

        await link_state_and_screenshots(bridge)

        await call(bridge, "getNetwork", {})

        if args.cleanup:
            await call(bridge, "removeDevice", {"deviceNames": DEVICE_NAMES})

        print(
            f"\ndone — {failed} failure(s). "
            f"{'Left devices in workspace.' if not args.cleanup else 'Cleaned up.'}"
        )
        return 1 if failed else 0
    finally:
        await bridge.stop()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
