from __future__ import annotations

import argparse
import asyncio
import re
import tempfile
from pathlib import Path

from mcp_server.bridge import PTBridge
from mcp_server.files import call_file_tool
from mcp_server.ios import configure_ios_device
from mcp_server.pc import run_pc_command
from mcp_server.programs import run_device_code
from mcp_server.tools import DEVICE_MODELS
from mcp_server.trace import explain_ping
from mcp_server.wireless import connect_wireless

INTERFACE_JS = (
    Path(__file__).resolve().parent.parent
    / "extension"
    / "source"
    / "interface"
    / "interface.js"
)
failed = 0


NO_PORTS = {"MCU-PT", "Old Car", "LCD"}


class DevBridge:
    def __init__(self, bridge: PTBridge) -> None:
        self._bridge = bridge
        table = INTERFACE_JS.read_text().split("var TOOL_ARGS = {", 1)[1]
        self._order = {
            name: re.findall(r'"(\w+)"', names)
            for name, names in re.findall(
                r"(\w+):\s*\[(.*?)\]", table.split("};", 1)[0], re.DOTALL
            )
        }

    async def call_tool(
        self, name: str, args: dict, timeout: float | None = None
    ) -> dict:
        ordered = [args.get(key) for key in self._order[name]]
        return await self._bridge.call_tool(
            "devCall", {"name": name, "args": ordered}, timeout=timeout
        )


def check(ok: bool, title: str, detail: object = "") -> None:
    global failed
    failed += not ok
    print(f"[{'ok ' if ok else 'ERR'}] {title}{f': {detail}' if detail else ''}")


async def device_models(pt) -> None:
    names = {f"T{i}": model for i, model in enumerate(DEVICE_MODELS)}
    built = await pt.call_tool(
        "buildTopology",
        {
            "devices": [
                {
                    "deviceName": name,
                    "deviceModel": model,
                    "x": 80 + 110 * (i % 8),
                    "y": 80 + 110 * (i // 8),
                }
                for i, (name, model) in enumerate(names.items())
            ],
            "stopOnError": False,
        },
    )
    errors = {
        r["deviceName"]: r["message"]
        for r in built.get("deviceResults", [])
        if not r["success"]
    }
    net = await pt.call_tool("getNetwork", {})
    check(net.get("success") is True, "getNetwork with every model", net.get("error"))
    found = {d["name"]: d for d in net.get("result", {}).get("devices", [])}
    for name, model in names.items():
        ports = [p["name"] for p in found.get(name, {}).get("interfaces", [])]
        ok = name in found and (bool(ports) or model in NO_PORTS)
        check(ok, f"model {model}", errors.get(name) or ports[:6])
    await pt.call_tool("removeDevice", {"deviceNames": list(names)})


async def build(pt, *devices: tuple[str, str]) -> None:
    await pt.call_tool(
        "buildTopology",
        {
            "devices": [
                {"deviceName": n, "deviceModel": m, "x": 150 + 150 * i, "y": 200}
                for i, (n, m) in enumerate(devices)
            ]
        },
    )


async def cables(pt) -> None:
    ports = [
        ("3650-24PS", "GigabitEthernet1/0/1"),
        ("Switch-PT", "FastEthernet0/1"),
        ("2950T-24", "FastEthernet0/1"),
        ("Linksys-WRT300N", "Ethernet 1"),
        ("Linksys-WRT300N", "Internet"),
        ("HomeRouter-PT-AC", "GigabitEthernet 1"),
        ("AccessPoint-PT", "Port 0"),
        ("5505", "Ethernet0/1"),
        ("Cable-Modem-PT", "Port 1"),
        ("DSL-Modem-PT", "Port 1"),
        ("Cloud-PT", "Ethernet6"),
    ]
    devices, links = [], []
    for i, (model, port) in enumerate(ports):
        x = 80 + 95 * i
        devices += [
            {"deviceName": f"D{i}", "deviceModel": model, "x": x, "y": 100},
            {"deviceName": f"P{i}", "deviceModel": "PC-PT", "x": x, "y": 260},
        ]
        links.append(
            {
                "device1Name": f"D{i}",
                "device1Interface": port,
                "device2Name": f"P{i}",
                "device2Interface": "FastEthernet0",
                "linkType": "auto",
            }
        )
    await pt.call_tool(
        "buildTopology", {"devices": devices, "links": links, "stopOnError": False}
    )
    lit: dict[str, str] = {}
    for _ in range(30):  # a 5505 needs about 20 seconds to start
        net = await pt.call_tool("getNetwork", {})
        lit = {
            d["name"]: p["light"]
            for d in net["result"]["devices"]
            for p in d["interfaces"]
            if p["in_use"]
        }
        if all(lit.get(f"D{i}") in ("green", "amber") for i in range(len(ports))):
            break
        await asyncio.sleep(1)
    for i, (model, port) in enumerate(ports):
        light = lit.get(f"D{i}")
        check(light in ("green", "amber"), f"cable {model} {port}", light or "no link")
    await pt.call_tool(
        "removeDevice", {"deviceNames": [d["deviceName"] for d in devices]}
    )


async def fiber(pt) -> None:
    await build(pt, ("FS1", "Switch-PT"), ("FS2", "Switch-PT"))
    ends = {
        "device1Name": "FS1",
        "device1Interface": "FastEthernet4/1",
        "device2Name": "FS2",
        "device2Interface": "FastEthernet4/1",
    }
    res = await pt.call_tool("addLink", {**ends, "linkType": "fiber"})
    check(res.get("success") is True, "fiber between switches", res.get("error"))
    await pt.call_tool("removeDevice", {"deviceNames": ["FS1", "FS2"]})


async def wifi_router(pt) -> None:
    await build(pt, ("WR1", "Linksys-WRT300N"), ("TAB1", "TabletPC-PT"))
    res = await connect_wireless(pt, "TAB1")
    check(res.get("accessPoint") == "WR1", "tablet joined", res.get("error") or "WR1")
    await pt.call_tool("configurePcIp", {"deviceName": "TAB1", "dhcpEnabled": True})
    address = ""
    for _ in range(30):
        state = await pt.call_tool("readWireless", {"deviceName": "TAB1"})
        address = str(state.get("ipaddress"))
        if address.startswith("192.168."):
            break
        await asyncio.sleep(0.5)
    check(address.startswith("192.168."), "tablet DHCP over Wi-Fi", address)
    await pt.call_tool("removeDevice", {"deviceNames": ["WR1", "TAB1"]})


async def wifi_laptops(pt) -> None:
    await build(
        pt, ("LT1", "Laptop-PT"), ("AP1", "AccessPoint-PT"), ("LT2", "Laptop-PT")
    )
    for name, ip in (("LT1", "192.168.5.1"), ("LT2", "192.168.5.2")):
        res = await connect_wireless(pt, name)
        check(res.get("accessPoint") == "AP1", f"{name} joined", res.get("error"))
        res = await pt.call_tool(
            "configurePcIp",
            {"deviceName": name, "ipaddress": ip, "subnetMask": "255.255.255.0"},
        )
        check(res.get("success") is True, f"{name} address", res.get("error", ip))
    ping = await run_pc_command(pt, "LT1", "ping 192.168.5.2", timeout_ms=30000)
    check("Reply from 192.168.5.2" in str(ping.get("output")), "ping over Wi-Fi")


async def command_line(pt) -> None:
    models = {
        "R1841": ("1841", "FastEthernet0/0"),
        "R4321": ("ISR4321", "GigabitEthernet0/0/0"),
        "R4331": ("ISR4331", "GigabitEthernet0/0/0"),
        "S2950": ("2950T-24", None),
        "S3650": ("3650-24PS", None),
        "SPT": ("Switch-PT", None),
        "F5505": ("5505", None),
        "F5506": ("5506-X", None),
    }
    await build(pt, *((name, model) for name, (model, _) in models.items()))

    async def configure(name: str, port: str | None) -> None:
        lines = [f"hostname {name}X"]
        if port:
            lines += [f"interface {port}", "ip address 10.9.9.1 255.255.255.0", "exit"]
        firewall = name.startswith("F")
        lines.append("show version" if firewall else "show ip interface brief")
        res = await configure_ios_device(pt, name, "\n".join(lines), save=False)
        output = str((res.get("results") or [{}])[-1].get("output"))
        good = res.get("success") is True and (not port or "10.9.9.1" in output)
        if firewall:
            bad = await configure_ios_device(pt, name, "bogus command", save=True)
            good = good and bad.get("success") is False and bad.get("saved") is True
            res = [res, bad]
        check(good, f"commands on {models[name][0]}", "" if good else res)

    await asyncio.gather(*(configure(n, port) for n, (_, port) in models.items()))
    await pt.call_tool("removeDevice", {"deviceNames": list(models)})


async def files(pt) -> None:
    with tempfile.TemporaryDirectory() as folder:
        args = {"path": f"{Path(folder).resolve()}/lab3"}
        res = await call_file_tool(pt, "saveNetwork", args)
        check(res.get("success") is True, "save", res.get("error") or res.get("bytes"))
        res = await call_file_tool(pt, "saveNetwork", args)
        check(res.get("success") is False, "second save refused")
        res = await call_file_tool(pt, "saveNetwork", {**args, "overwrite": True})
        check(res.get("success") is True, "overwrite", res.get("error", ""))
        res = await call_file_tool(pt, "openNetwork", args)
        check(res.get("success") is False, "open refused while devices are present")
        res = await call_file_tool(pt, "openNetwork", {**args, "discardCurrent": True})
        check(res.get("deviceCount") == 3, "open", res.get("error") or res)


async def explained_pings(pt) -> None:
    pcs = {"E1": "192.168.1", "E2": "192.168.2"}
    await pt.call_tool(
        "buildTopology",
        {
            "devices": [
                {"deviceName": "E1", "deviceModel": "PC-PT", "x": 150, "y": 200},
                {"deviceName": "ER", "deviceModel": "2911", "x": 350, "y": 200},
                {"deviceName": "E2", "deviceModel": "PC-PT", "x": 550, "y": 200},
            ],
            "links": [
                {
                    "device1Name": pc,
                    "device1Interface": "FastEthernet0",
                    "device2Name": "ER",
                    "device2Interface": f"GigabitEthernet0/{i}",
                    "linkType": "auto",
                }
                for i, pc in enumerate(pcs)
            ],
            "pcConfigs": [
                {
                    "deviceName": pc,
                    "dhcpEnabled": False,
                    "ipaddress": f"{subnet}.10",
                    "subnetMask": "255.255.255.0",
                    "defaultGateway": f"{subnet}.1",
                }
                for pc, subnet in pcs.items()
            ],
        },
    )
    lines = []
    for i, subnet in enumerate(pcs.values()):
        lines += [
            f"interface g0/{i}",
            f"ip address {subnet}.1 255.255.255.0",
            "no shutdown",
        ]
    await configure_ios_device(pt, "ER", lines, save=False)
    await asyncio.sleep(3)
    res = await explain_ping(pt, "E1", "E2")
    check(res.get("reachable") is True, "explained ping that works", res.get("why"))
    await configure_ios_device(
        pt,
        "ER",
        "access-list 100 deny icmp any any\ninterface g0/1\nip access-group 100 out",
        save=False,
    )
    res = await explain_ping(pt, "E1", "E2")
    why = " ".join(res.get("why") or [])
    check(
        res.get("stoppedAt") == "ER" and "deny icmp any any" in why,
        "explained ping blocked by an access list",
    )
    mode = await pt.call_tool("getSimulationStatus", {})
    check(mode["result"]["mode"] == "realtime", "back in realtime mode")

    zone = await pt.call_tool(
        "drawZone", {"label": "Office", "deviceNames": ["E1", "ER"], "color": "green"}
    )
    note = await pt.call_tool("addNote", {"text": "Core", "x": 330, "y": 80})
    ids = (zone.get("ids") or []) + (note.get("ids") or [])
    gone = await pt.call_tool("removeDrawings", {"ids": ids})
    check(len(ids) == 6 and gone.get("success") is True, "zone and note")
    await pt.call_tool("removeDevice", {"deviceNames": ["E1", "ER", "E2"]})


async def smart_devices(pt) -> None:
    models = {"B1": "SBC-PT", "C1": "Old Car", "L1": "Light"}
    await pt.call_tool(
        "buildTopology",
        {
            "devices": [
                {"deviceName": name, "deviceModel": model, "x": 150, "y": 100 + 130 * i}
                for i, (name, model) in enumerate(models.items())
            ]
        },
    )
    await asyncio.sleep(1.5)

    async def car_x() -> float:
        info = await pt.call_tool("getDeviceInfo", {"deviceName": "C1"})
        return info["result"]["device"]["x"]

    res = await run_device_code(pt, "B1", "print(6 * 7)")
    check(res.get("output") == "42", "Python on an SBC", res)
    res = await run_device_code(pt, "L1", "setState(2)")
    check(res.get("success") is True, "light switched on")
    res = await run_device_code(pt, "L1", "print(1)")
    check(res.get("success") is False, "code error reported", res.get("error"))
    res = await run_device_code(pt, "L1", "Serial.println(typeof setState);")
    check(res.get("output") == "function", "works again after an error", res)
    before = await car_x()
    drive = "function loop() { if (getX() < 700) moveBy(6, 0); delay(50); }"
    await run_device_code(pt, "C1", drive)
    check(await car_x() > before, "car drives")
    await pt.call_tool("removeDevice", {"deviceNames": list(models)})


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dev", action="store_true", help="use userfunctions.js")
    opts = parser.parse_args()

    bridge = PTBridge()
    await bridge.start()
    try:
        print("open Packet Tracer -> Extensions -> Packet Tracer MCP")
        await bridge.wait_until_connected(timeout=60)
        pt = bridge
        if opts.dev:
            loaded = await bridge.call_tool("devReload", {})
            if not loaded.get("success"):
                print(loaded.get("error"))
                return 1
            pt = DevBridge(bridge)

        net = await pt.call_tool("getNetwork", {})
        if net.get("result", {}).get("deviceCount") != 0:
            print(
                "The workspace is not empty. Save your work, choose File > New, retry."
            )
            return 1

        await device_models(pt)
        await asyncio.gather(command_line(pt), cables(pt))
        await fiber(pt)
        await explained_pings(pt)
        await smart_devices(pt)
        await wifi_router(pt)
        await wifi_laptops(pt)
        await files(pt)
        await pt.call_tool("removeDevice", {"deviceNames": ["AP1", "LT1", "LT2"]})
    finally:
        await bridge.stop()
    print(f"\ndone: {failed} failure(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
