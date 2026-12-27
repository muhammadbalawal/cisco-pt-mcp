from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parent.parent / "extension" / "source"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")

FAKE_PT = r"""
const fs = require("fs"), vm = require("vm");
const calls = [];
const files = {};
const devices = [];
const links = [];

function port(name, extra) {
  return Object.assign({
    getName: () => name, getLink: () => null, set: {},
    setIpSubnetMask(ip, mask) { this.set.ip = ip; this.set.mask = mask; },
    setDefaultGateway(ip) { this.set.gateway = ip; },
    setDnsServerIp(ip) { this.set.dns = ip; },
    setDhcpClientFlag(on) { this.set.dhcp = on; },
    getIpAddress: () => "0.0.0.0", getSubnetMask: () => "0.0.0.0",
    getMacAddress: () => "",
  }, extra);
}
function device(name, type, ports, extra) {
  const d = Object.assign({
    ports, power: true, card: "PT-LAPTOP-NM-1CFE", refuse: [],
    getName: () => name, getType: () => type,
    getPortCount() { return this.ports.length; },
    getPortAt(i) { return this.ports[i]; },
    getPort(n) { return this.ports.find((p) => p.getName() === n) || null; },
    getPower() { return this.power; },
    setPower(on) { this.power = on; calls.push("power " + on); },
    setDhcpFlag(on) { this.dhcpFlag = on; },
    getProcess: () => null, getModel: () => "", isDesktopAvailable: () => false,
    getCenterXCoordinate: () => 100.4, getCenterYCoordinate: () => 200,
    getRootModule() {
      return { getModuleAt: () => ({ getModuleNameAsString: () => this.card }) };
    },
    removeModule() { this.card = ""; this.ports = []; return true; },
    addModule(slot, kind, model) {
      if (this.refuse.includes(model)) return false;
      this.card = model;
      this.ports = [port(/-1W$/.test(model) ? "Wireless0" : "FastEthernet0")];
      return true;
    },
  }, extra);
  devices.push(d);
  return d;
}

const app = {
  saveWorks: true, openCode: 0,
  fileSaveAsNoPrompt(path) {
    calls.push("save " + path);
    if (this.saveWorks) files[path] = { size: 10, time: Date.now(), sum: Math.random() };
  },
  fileNew(ask) { calls.push("new " + ask); devices.length = 0; return true; },
  fileOpen(path) { calls.push("open " + path); return this.openCode; },
};
global.ipc = {
  network: () => ({
    getDevice: (n) => devices.find((d) => d.getName() === n) || null,
    getDeviceCount: () => devices.length,
    getDeviceAt: (i) => devices[i],
    getLinkCount: () => links.length,
    getLinkAt: (i) => links[i],
  }),
  appWindow: () => app,
  systemFileManager: () => ({
    directoryExists: (p) => p === "/labs",
    fileExists: (p) => p in files,
    getFileSize: (p) => files[p].size,
    getFileModificationTime: (p) => files[p].time,
    getFileCheckSum: (p) => files[p].sum,
  }),
};
for (const f of ["devices.js", "links.js", "modules.js", "userfunctions.js"])
  vm.runInThisContext(fs.readFileSync(process.argv[1] + "/" + f, "utf8"), f);
"""


def run_js(body: str) -> dict:
    script = f"{FAKE_PT}\nconst out = (() => {{ {body} }})();\nconsole.log(JSON.stringify(out));"
    done = subprocess.run(
        ["node", "-e", script, str(SOURCE)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_pc_ip_goes_to_the_wired_port():
    out = run_js("""
      const d = device("PC1", 8, [port("Bluetooth"), port("FastEthernet0")]);
      const r = configurePcIp("PC1", undefined, "10.0.0.2", "255.0.0.0", "10.0.0.1");
      return { r, set: d.getPort("FastEthernet0").set };
    """)
    assert out["r"]["success"] is True
    assert out["set"] == {"ip": "10.0.0.2", "mask": "255.0.0.0", "gateway": "10.0.0.1"}


def test_pc_ip_goes_to_wifi_when_there_is_no_wired_port():
    out = run_js("""
      const d = device("LT1", 18, [port("Bluetooth"), port("Wireless0")]);
      const r = configurePcIp("LT1", true);
      return { r, set: d.getPort("Wireless0").set };
    """)
    assert out["r"]["success"] is True
    assert out["set"] == {"dhcp": True}


def test_pc_ip_refuses_a_router():
    out = run_js("""
      const d = device("R1", 0, [port("GigabitEthernet0/0")]);
      const r = configurePcIp("R1", undefined, "10.0.0.1", "255.0.0.0");
      return { r, set: d.ports[0].set };
    """)
    assert out["r"]["success"] is False
    assert out["set"] == {}


def test_network_with_a_wifi_radio_lists_only_the_cables():
    out = run_js("""
      const model = { getModel: () => "x" };
      const a = device("AP1", 7, [port("Port 0")], model);
      const b = device("SW1", 1, [port("FastEthernet0/1")], model);
      a.ports[0].getOwnerDevice = () => a;
      b.ports[0].getOwnerDevice = () => b;
      links.push({ getConnectionType: () => 8109, getPort: () => a.ports[0] });
      links.push({ getConnectionType: () => 8100,
                   getPort1: () => a.ports[0], getPort2: () => b.ports[0] });
      return getNetwork();
    """)
    assert out["success"] is True, out
    assert out["result"]["deviceCount"] == 2
    assert out["result"]["connectionCount"] == 1
    assert out["result"]["connections"][0]["to"] == "SW1"


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [("true", "false", "straight"), ("false", "false", "cross")],
)
def test_auto_cable_follows_the_port_wiring(first, second, expected):
    out = run_js(f"""
      const wired = (straight) => ({{ getType: () => 3, isStraightPins: () => straight }});
      device("A", 11, [port("Ethernet 1", wired({first}))]);
      device("B", 8, [port("FastEthernet0", wired({second}))]);
      return autoLinkCandidates("A", "Ethernet 1", "B", "FastEthernet0");
    """)
    assert out[0] == expected


FIREWALL = """
  const sent = [];
  let prompt = "ciscoasa>", output = "";
  const next = { "enable": "Password:", "": "ciscoasa#",
                 "configure terminal": "ciscoasa(config)#" };
  device("FW1", 27, [], {
    isBooting: () => BOOTING, skipBoot() {}, getCommandLine: () => null,
    getConsoleLine: () => ({
      getPrompt: () => prompt, getMode: () => /config/.test(prompt) ? "global" : "user",
      getOutput: () => output,
      enterChar() {},
      enterCommand(c) {
        sent.push(c); output += prompt + c + "\\n";
        prompt = next[c] || prompt; output += prompt;
      } }) });
  ipc.options = () => ({ isLoggingEnabled: () => true });
  const ready = iosSession("FW1", { op: "prepare" });
  if (ready.success) iosSession("FW1", { op: "send", commands: ["show version"] });
  return { ready, sent };
"""


def test_firewall_console_is_reached_and_show_has_no_do():
    out = run_js(FIREWALL.replace("BOOTING", "false"))
    assert out["ready"]["success"] is True, out
    assert out["sent"] == ["enable", "", "configure terminal", "show version"]


def test_firewall_paging_and_errors():
    out = run_js("""
      const pages = ["fw#show x\\nline 1\\n<--- More --->",
                     "fw#show x\\nline 1\\n<--- More --->\\nline 2\\nfw#"];
      let page = 0;
      const cli = { getOutput: () => pages[page], enterChar() { page = 1; } };
      const text = iosReadPaged(cli, "fw#", "show x").text;
      return { page, clean: iosCleanOutput(text, "show x", "fw#"),
               bad: iosRejected("bogus\\nERROR: % Invalid input detected") };
    """)
    assert out["page"] == 1
    assert "More" not in out["clean"]
    assert "line 2" in out["clean"]
    assert out["bad"] is True


def test_firewall_that_is_starting_up_says_so():
    out = run_js(FIREWALL.replace("BOOTING", "true"))
    assert out["ready"]["success"] is False
    assert out["ready"]["booting"] is True
    assert out["sent"] == []


def test_wifi_card_replaces_the_wired_one():
    out = run_js("""
      const d = device("LT1", 18, [port("FastEthernet0")]);
      const r = startWireless("LT1");
      return { r, card: d.card, power: d.power };
    """)
    assert out["r"] == {"success": True, "cardInstalled": True}
    assert out["card"] == "PT-LAPTOP-NM-1W"
    assert out["power"] is True


def test_wifi_refuses_to_drop_a_cable():
    out = run_js("""
      const d = device("LT1", 18, [port("FastEthernet0", { getLink: () => ({}) })]);
      return { r: startWireless("LT1"), card: d.card, calls };
    """)
    assert out["r"]["success"] is False
    assert "removeLink" in out["r"]["error"]
    assert out["card"] == "PT-LAPTOP-NM-1CFE"
    assert out["calls"] == []


def test_wifi_puts_the_old_card_back_on_failure():
    out = run_js("""
      const d = device("LT1", 18, [port("FastEthernet0")], { refuse: ["PT-LAPTOP-NM-1W"] });
      return { r: startWireless("LT1"), card: d.card, power: d.power };
    """)
    assert out["r"]["success"] is False
    assert out["card"] == "PT-LAPTOP-NM-1CFE"
    assert out["power"] is True


def test_wifi_refuses_a_router():
    out = run_js("""
      device("R1", 0, [port("GigabitEthernet0/0")]);
      return { r: startWireless("R1"), calls };
    """)
    assert out["r"]["success"] is False
    assert out["calls"] == []


CLIENT_AND_AP = """
  const joined = MAC;
  device("LT1", 18, [port("Bluetooth"), port("Wireless0")], {
    getProcess: (n) => n === "WirelessClientProcess"
      ? { getCurrentApMac: () => joined, getSsid: () => "Default" } : null });
  device("AP1", 7, [port("Port 0")], {
    getProcess: (n) => n === "WirelessServerProcess"
      ? { getSsid: () => "Default", getEncryptType: () => 0,
          getPort: () => port("Port 1", { getMacAddress: () => "00D0.BA11.0001" }) } : null });
  return { read: readWireless("LT1"), start: startWireless("LT1"), calls };
"""


def test_wifi_status_names_the_access_point():
    out = run_js(CLIENT_AND_AP.replace("MAC", '"00d0ba110001"'))
    assert out["read"]["associated"] is True
    assert out["read"]["accessPoint"] == "AP1"
    assert out["start"] == {"success": True, "cardInstalled": False}
    assert out["calls"] == []


def test_wifi_status_when_not_joined():
    out = run_js(CLIENT_AND_AP.replace("MAC", '"0000.0000.0000"'))
    assert out["read"]["associated"] is False
    assert out["read"]["accessPoints"] == [
        {"name": "AP1", "ssid": "Default", "open": True}
    ]
    assert out["calls"] == ["power false", "power true"]


def test_save_new_file():
    out = run_js('return { r: saveNetwork("/labs/a.pkt"), calls };')
    assert out["r"]["success"] is True
    assert out["r"]["bytes"] == 10
    assert out["calls"] == ["save /labs/a.pkt"]


def test_save_refuses_a_missing_folder():
    out = run_js('return { r: saveNetwork("/nope/a.pkt"), calls };')
    assert out["r"]["success"] is False
    assert out["calls"] == []


def test_save_overwrites_only_when_told():
    out = run_js("""
      files["/labs/a.pkt"] = { size: 5, time: 1, sum: "old" };
      const refused = saveNetwork("/labs/a.pkt");
      const before = calls.length;
      return { refused, before, forced: saveNetwork("/labs/a.pkt", true) };
    """)
    assert out["refused"]["success"] is False
    assert "overwrite" in out["refused"]["error"]
    assert out["before"] == 0
    assert out["forced"]["success"] is True


def test_save_reports_a_write_that_did_not_happen():
    out = run_js("""
      app.saveWorks = false;
      files["/labs/a.pkt"] = { size: 5, time: 1, sum: "old" };
      return { fresh: saveNetwork("/labs/b.pkt"), over: saveNetwork("/labs/a.pkt", true) };
    """)
    assert out["fresh"]["success"] is False
    assert out["over"]["success"] is False


def test_open_keeps_current_work_unless_told():
    out = run_js("""
      files["/labs/a.pkt"] = { size: 5, time: 1, sum: "x" };
      device("Power Distribution Device0", 45, []);
      device("R1", 0, []);
      const refused = openNetwork("/labs/a.pkt");
      const before = calls.length;
      return { refused, before, forced: openNetwork("/labs/a.pkt", true), calls };
    """)
    assert out["refused"]["success"] is False
    assert "1 device" in out["refused"]["error"]
    assert "discardCurrent" in out["refused"]["error"]
    assert out["before"] == 0
    assert out["forced"]["success"] is True
    assert out["calls"] == ["new false", "open /labs/a.pkt"]


def test_open_missing_file_leaves_the_workspace_alone():
    out = run_js('return { r: openNetwork("/labs/none.pkt", true), calls };')
    assert out["r"]["success"] is False
    assert out["calls"] == []


def test_open_reports_a_bad_file():
    out = run_js("""
      app.openCode = 3;
      files["/labs/a.pkt"] = { size: 5, time: 1, sum: "x" };
      return openNetwork("/labs/a.pkt");
    """)
    assert out["success"] is False
    assert "code 3" in out["error"]


PING = """
  let mode = false, frames = [], code = 0;
  const sent = [];
  const frame = (dev, status, reasons, out) => ({
    getDevice: () => ({ getName: () => dev }), getPreviousDevice: () => null,
    getInPort: () => null, getOutPortCount: () => (out ? 1 : 0),
    getOutPort() { if (!out) throw new Error("no port"); return port(out); },
    getUserTrafficType: () => 0, getSourceString: () => "", getDestinationString: () => "",
    getFlowChartNodeCount: () => reasons.length, getDecisionAt: (i) => reasons[i],
    isFrameAccepted: () => status === "accepted", isFrameDropped: () => status === "dropped",
    isFrameNotForwarded: () => false, isFrameUnexpected: () => false,
    isFrameCollidedOnLink: () => false, isFrameCollidedAtDevice: () => false,
    isFrameBuffered: () => false, isFrameOnTransit: () => false,
    isFrameSent: () => status === "sent",
  });
  const sim = {
    isSimulationMode: () => mode, setSimulationMode(on) { mode = on; },
    getFrameInstanceCount: () => frames.length, getFrameInstanceAt: (i) => frames[i],
    forward() { frames.push(frame("R1", "dropped", ["The ACL denies the packet.", " "])); },
  };
  ipc.simulation = () => sim;
  app.getUserCreatedPDU = () => ({
    addSimplePdu(a, b) { sent.push(a + ">" + b); return code; },
    newScenarioBtn_clicked() { sent.push("new scenario"); },
    deleteScenarioBtn_clicked() { sent.push("delete scenario"); },
  });
  device("PC1", 8, []); device("PC2", 8, []);
"""


def test_trace_uses_its_own_scenario_and_restores_the_mode():
    out = run_js(
        PING
        + """
      const start = tracePing({ op: "start", source: "PC1", destination: "PC2" });
      const step = tracePing({ op: "step", steps: 1 });
      const during = mode;
      tracePing({ op: "finish", wasSimulation: start.wasSimulation });
      return { start, step, during, after: mode, sent };
    """
    )
    assert out["start"] == {"success": True, "wasSimulation": False}
    assert out["sent"] == ["new scenario", "PC1>PC2", "delete scenario"]
    assert out["step"]["hops"] == [
        {
            "device": "R1",
            "protocol": "ICMP",
            "status": "dropped",
            "reasons": ["The ACL denies the packet."],
        }
    ]
    assert out["during"] is True
    assert out["after"] is False


def test_trace_deletes_its_scenario_when_the_ping_is_rejected():
    out = run_js(
        PING
        + """
      code = 3; mode = true;
      const r = tracePing({ op: "start", source: "PC1", destination: "PC2" });
      return { r, mode, sent };
    """
    )
    assert out["r"]["success"] is False
    assert out["sent"][-1] == "delete scenario"
    assert out["mode"] is True


def test_trace_with_an_unknown_device_changes_nothing():
    out = run_js(
        PING
        + """
      const r = tracePing({ op: "start", source: "PC1", destination: "PC9" });
      return { r, mode, sent };
    """
    )
    assert out["r"]["success"] is False
    assert "PC9" in out["r"]["error"]
    assert out["mode"] is False
    assert out["sent"] == []


CANVAS = """
  const drawn = [];
  let n = 0;
  const view = { scale: 1, x: 0, y: 0 }, lines = {};
  const add = (kind) => (...a) => {
    const id = "{id" + (++n) + "}";
    lines[id] = [kind, ...a];
    drawn.push(lines[id]);
    return id;
  };
  const gone = [];
  app.getActiveWorkspace = () => ({ getLogicalWorkspace: () => ({
    getIncNoteZOrder: () => 1, addNote: add("note"),
    drawLine(sx, sy, ex, ey, ...rest) {
      const at = [sx, ex].map((x) => Math.round(x * view.scale + view.x))
        .concat([sy, ey].map((y) => Math.round(y * view.scale + view.y)));
      return add("line")(at[0], at[2], at[1], at[3], ...rest);
    },
    getLineItemData: (id) => lines[id].slice(1, 5).map(String),
    removeCanvasItem(id) {
      gone.push(id);
      if (lines[id]) drawn.splice(drawn.indexOf(lines[id]), 1);
      return id !== "{nope}";
    },
  }) });
  const at = (x, y) => ({ getCenterXCoordinate: () => x, getCenterYCoordinate: () => y });
  device("PC1", 8, [], at(100, 200)); device("PC2", 8, [], at(300, 260));
"""


def test_zone_surrounds_the_devices():
    out = run_js(
        CANVAS + 'return { r: drawZone("Sales", ["PC1", "PC2"], "red"), drawn };'
    )
    assert out["r"]["success"] is True
    assert len(out["r"]["ids"]) == 5
    lines = [d for d in out["drawn"] if d[0] == "line"]
    xs = [x for d in lines for x in (d[1], d[3])]
    ys = [y for d in lines for y in (d[2], d[4])]
    assert min(xs) < 100 and max(xs) > 300
    assert min(ys) < 200 and max(ys) > 260
    assert all(d[-3:] == [220, 53, 69] for d in lines)
    assert [d[-1] for d in out["drawn"] if d[0] == "note"] == ["Sales"]


def test_zone_stays_in_place_when_zoomed_and_scrolled():
    draw = 'drawZone("Sales", ["PC1", "PC2"]);'
    normal = run_js(CANVAS + draw + "return drawn;")
    moved = run_js(
        CANVAS
        + "Object.assign(view, { scale: 4 / 3, x: 40, y: 1072 });"
        + draw
        + "return drawn;"
    )
    assert [d[0] for d in moved] == ["line"] * 4 + ["note"]
    for a, b in zip(normal, moved, strict=True):
        end = 5 if a[0] == "line" else 3
        assert all(abs(p - q) <= 2 for p, q in zip(a[1:end], b[1:end], strict=True))


def test_fiber_uses_the_code_this_packet_tracer_accepts():
    out = run_js("""
      const tried = [];
      app.getActiveWorkspace = () => ({ getLogicalWorkspace: () => ({
        createLink(a, p, b, q, type) { tried.push(type); return type === 8117; } }) });
      device("S1", 1, [port("FastEthernet4/1")]);
      device("S2", 1, [port("FastEthernet4/1")]);
      const f = "FastEthernet4/1";
      return { r: addLink("S1", f, "S2", f, "fiber"), tried };
    """)
    assert out["r"]["success"] is True
    assert out["tried"] == [8103, 8117]


def test_zone_with_an_unknown_device_draws_nothing():
    out = run_js(CANVAS + 'return { r: drawZone("Sales", ["PC1", "PC9"]), drawn };')
    assert out["r"]["success"] is False
    assert "PC9" in out["r"]["error"]
    assert out["drawn"] == []


def test_remove_drawings_reports_ids_that_are_gone():
    out = run_js(CANVAS + 'return { r: removeDrawings(["{id1}", "{nope}"]), gone };')
    assert out["gone"] == ["{id1}", "{nope}"]
    assert out["r"]["success"] is False
    assert out["r"]["removed"] == ["{id1}"]
    assert out["r"]["notFound"] == ["{nope}"]


PROGRAM = """
  const ran = [];
  let log = "Starting Light (JavaScript)...\\n", access = false;
  const programmable = {
    getProgrammingSerialOutputs: () => log, isProjectRunning: (n) => log.includes(n),
    runProject(n) { ran.push("start " + n); log += "Starting " + n + "...\\n"; return true; },
    runCodeInProject(n, code) { ran.push(n + ": " + code); log += "hi\\n"; return true; },
  };
  ipc.options = () => ({
    isExternalNetworkAccessEnabled: () => access,
    setEnableExternalNetworkAccess(on) { access = on; } });
  device("L1", 39, [], programmable);
"""


def test_device_code_runs_in_the_program_of_the_device():
    out = run_js(
        PROGRAM
        + """
      const ready = deviceProgram("L1", { op: "prepare" });
      const run = deviceProgram("L1", { op: "run", project: ready.project, code: "setState(2)" });
      return { ready, run, ran, read: deviceProgram("L1", { op: "read", since: run.since }) };
    """
    )
    assert out["ready"] == {
        "success": True,
        "project": "Light (JavaScript)",
        "language": "JavaScript",
        "started": False,
    }
    assert out["ran"] == ["Light (JavaScript): setState(2)"]
    assert out["read"]["output"] == "hi\n"


def test_an_idle_mini_computer_gets_a_python_program():
    out = run_js(
        PROGRAM
        + """
      log = ""; device("B1", 37, [], programmable);
      return { r: deviceProgram("B1", { op: "prepare" }), ran };
    """
    )
    assert out["r"]["language"] == "Python"
    assert out["r"]["started"] is True
    assert out["ran"] == ["start Blink (Python)"]


def test_a_program_stopped_by_an_error_is_restarted():
    out = run_js(
        PROGRAM
        + """
      programmable.isProjectRunning = () => false;
      device("L2", 39, [], programmable);
      return { r: deviceProgram("L2", { op: "prepare" }), ran };
    """
    )
    assert out["r"]["project"] == "Light (JavaScript)"
    assert out["r"]["started"] is True
    assert out["ran"] == ["start Light (JavaScript)"]


def test_device_without_programs_is_refused():
    out = run_js('device("R1", 0, []); return deviceProgram("R1", { op: "prepare" });')
    assert out["success"] is False
    assert "SBC-PT" in out["error"]


def test_real_network_code_needs_the_setting():
    out = run_js(
        PROGRAM
        + """
      const code = "var s = new RealHTTPServer();";
      const blocked = deviceProgram("L1", { op: "run", project: "P", code });
      const before = ran.length;
      const set = setInternetAccess(true);
      const allowed = deviceProgram("L1", { op: "run", project: "P", code });
      return { blocked, before, set, allowed: allowed.success };
    """
    )
    assert out["blocked"]["success"] is False
    assert "setInternetAccess" in out["blocked"]["error"]
    assert out["before"] == 0
    assert out["set"] == {"success": True, "enabled": True, "wasEnabled": False}
    assert out["allowed"] is True


def test_network_reports_where_devices_are():
    out = run_js("""
      device("PC1", 8, []);
      return getNetwork();
    """)
    assert (out["result"]["devices"][0]["x"], out["result"]["devices"][0]["y"]) == (
        100,
        200,
    )
