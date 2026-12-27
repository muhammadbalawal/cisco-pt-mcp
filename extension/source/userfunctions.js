// User-callable functions exposed by the cisco-pt-mcp bridge.
// Each returns { success: bool, ... } and is invoked via $se('runCode', 'return <fn>(<args>);').

function fail(prefix, err) {
  var msg = (err && (err.message || String(err))) || "unknown error";
  return { success: false, error: prefix ? prefix + ": " + msg : msg };
}

// Ordered candidate link types for 'auto', chosen from the two port
// types (Port.getType(): eConsole=0, eAux=1, eCopperEthernet=2,
// eCopperFastEthernet=3, eCopperGigabitEthernet=4, eFiber*=5-6,
// eSerial=7, eSmartSerial=8, eUsbPort=37, eCustomIO=39, eTty=42,
// eUsbConsole=43). createLink() validates compatibility itself, so the
// first candidate that returns true wins.
function autoLinkCandidates(device1Name, port1Name, device2Name, port2Name) {
  var d1 = ipc.network().getDevice(device1Name);
  var d2 = ipc.network().getDevice(device2Name);
  var t1 = -1, t2 = -1;
  if (d1 && d2) {
    var p1 = d1.getPort(port1Name);
    var p2 = d2.getPort(port2Name);
    if (p1) t1 = p1.getType();
    if (p2) t2 = p2.getType();
  } else {
    return ["straight", "cross"];
  }

  var copper = { 2: 1, 3: 1, 4: 1, 52: 1 };
  if (copper[t1] && copper[t2]) {
    return p1.isStraightPins() === p2.isStraightPins()
      ? ["cross", "straight"]
      : ["straight", "cross"];
  }
  if (t1 === 7 || t1 === 8 || t2 === 7 || t2 === 8) return ["serial"];
  if (t1 === 5 || t1 === 6 || t2 === 5 || t2 === 6) return ["fiber"];
  if (t1 === 39 || t2 === 39) return ["custom_io"];
  if (t1 === 37 || t2 === 37) return ["usb"];
  if (t1 === 0 || t1 === 1 || t1 === 42 || t1 === 43 ||
      t2 === 0 || t2 === 1 || t2 === 42 || t2 === 43) {
    return ["console", "roll"];
  }
  return ["straight", "cross", "console", "roll", "serial", "fiber",
          "coaxial", "phone", "cable", "octal", "cellular", "usb", "custom_io"];
}

// "deviceName|portName" key for in_use tracking. Port names repeat across
// devices (every PC has "FastEthernet0"), so resolve the owner via
// Port.getOwnerDevice() when the PT version provides it.
function portOwnerKey(port) {
  try {
    if (port.getOwnerDevice) {
      return port.getOwnerDevice().getName() + "|" + port.getName();
    }
  } catch (e) {}
  return "|" + port.getName();
}

function portOwnerName(port, fallbackMap) {
  try {
    if (port && port.getOwnerDevice) {
      return port.getOwnerDevice().getName();
    }
  } catch (e) {}
  return port ? fallbackMap[port.getName()] : null;
}

// Port.getLightStatus(): eOffLight=0, eAmberLight=1, eGreenLight=2, eBlink=3.
var LIGHT_NAMES = ["off", "amber", "green", "blink"];

// Link light and status of one port, as shown on the canvas. A field is
// null when this port type does not report it.
function portState(port) {
  var state = { light: null, portUp: null, protocolUp: null };
  try {
    var light = port.getLightStatus();
    state.light = LIGHT_NAMES[light] || String(light);
  } catch (e) {}
  try { state.portUp = port.isPortUp() === true; } catch (e2) {}
  try { state.protocolUp = port.isProtocolUp() === true; } catch (e3) {}
  return state;
}

function interfaceEntry(name, inUse, port) {
  var state = portState(port);
  return {
    name: name,
    in_use: inUse,
    light: state.light,
    portUp: state.portUp,
    protocolUp: state.protocolUp,
  };
}

// PT only records IOS commands while "Enable Logging" (Options ->
// Preferences) is on, and only commands entered after that point. The
// CommandLog object reports itself enabled even when that option is off,
// so switch the option itself. Returns true when logging is on.
function ensureCommandLogEnabled() {
  var on = false;
  var sources = [
    function () { return ipc.options(); },
    function () { return ipc.appWindow().getActiveFile().getOptions(); },
  ];
  for (var i = 0; i < sources.length; i++) {
    try {
      var opts = sources[i]();
      if (!opts) continue;
      if (!opts.isLoggingEnabled()) opts.setIsLoggingEnabled(true);
      if (opts.isLoggingEnabled()) on = true;
    } catch (e) {}
  }
  try {
    var log = ipc.commandLog();
    if (log.setEnabled && log.isEnabled && !log.isEnabled()) log.setEnabled(true);
  } catch (e2) {}
  return on;
}

// True when PT's "Enable Logging" option is already on.
function isCommandLogOptionOn() {
  try { return ipc.options().isLoggingEnabled() === true; } catch (e) { return false; }
}

// Device types PT places on its own and that are not part of the logical
// topology (45 = Power Distribution Device, added automatically by PT 9).
var HIDDEN_DEVICE_TYPES = { 45: true };

var ASA_TYPE = 27;

addDevice = function (deviceName, deviceModel, x, y) {
  try {
    var deviceType = allDeviceTypes[deviceModel];

    if (deviceType === undefined) {
      return {
        success: false,
        error: "Unknown device model: " + deviceModel,
      };
    }

    var originalDeviceName = ipc
      .appWindow()
      .getActiveWorkspace()
      .getLogicalWorkspace()
      .addDevice(deviceType, deviceModel, x, y);

    if (!originalDeviceName) {
      return {
        success: false,
        error: "Failed to add device " + deviceName + " (" + deviceModel + ")",
      };
    }

    var device = ipc.network().getDevice(originalDeviceName);
    device.setName(deviceName);

    if (deviceType <= 1 || deviceType == 16) {
      device.skipBoot();
    }

    return {
      success: true,
      message: "Device " + deviceName + " added successfully",
    };
  } catch (error) {
    return fail("Error adding device", error);
  }
};

addModule = function (deviceName, slot, model) {
  try {
    var device = ipc.network().getDevice(deviceName);

    if (!device) {
      return {
        success: false,
        error: "Device " + deviceName + " not found",
      };
    }

    var moduleType = allModuleTypes[model];

    if (moduleType === undefined) {
      return {
        success: false,
        error: "Unknown module model: " + model,
      };
    }

    // The API signature is addModule(string slotPath, ModuleType, model) —
    // the slot is a PATH string, not a bare index. Candidates: the given
    // slot plus every slot path discoverable in the device's module tree.
    // A bare number N is also tried as "0/N" and "N/0" (a WIC bay on a
    // 2811/2911 is "0/0", verified live on PT 8.0 and 9.0.1).
    var candidates = [];
    var pushCandidate = function (path) {
      if (candidates.indexOf(path) === -1) candidates.push(path);
    };
    if (slot !== undefined && slot !== null && slot !== "") {
      var slotText = String(slot).replace(/^\s+|\s+$/g, "");
      pushCandidate(slotText);
      if (/^\d+$/.test(slotText)) {
        pushCandidate("0/" + slotText);
        pushCandidate(slotText + "/0");
      }
    }
    try {
      var root = device.getRootModule && device.getRootModule();
      var mc = root && root.getModuleCount ? root.getModuleCount() : 0;
      for (var i = 0; i < mc; i++) {
        var child = root.getModuleAt(i);
        var path = child && child.getSlotPath ? child.getSlotPath() : null;
        if (path) pushCandidate(path);
      }
    } catch (e) {}

    var powerState = device.getPower();
    device.setPower(false);

    var result = false;
    var usedPath = null;
    for (var j = 0; j < candidates.length; j++) {
      try {
        result = device.addModule(candidates[j], moduleType, model);
      } catch (e2) {
        result = false;
      }
      if (result === true) {
        usedPath = candidates[j];
        break;
      }
    }

    if (powerState) {
      device.setPower(true);
      device.skipBoot();
    }

    if (result != true) {
      return {
        success: false,
        error: "Failed to add module " + model + " to " + deviceName + ". Every slot path was rejected (tried: " + candidates.join(", ") + "). The slot is a path string like \"0/0\" or \"0/1\"; check that the bay is free and that " + deviceName + " supports " + model + ".",
      };
    }

    return {
      success: true,
      message: "Module " + model + " added to " + deviceName + " slot " + usedPath,
      slotUsed: usedPath,
    };
  } catch (error) {
    return fail("Error adding module", error);
  }
};

// Ports like "RS 232", "Console" and WIC serials are never listed by
// getPortCount, but createLink() still resolves them by name. When the
// caller's port names fail, retry these known hidden names — wrong
// guesses just make createLink return false, so the sweep is cheap.
var HIDDEN_PORT_NAMES = {
  console: ["RS 232", "RS232", "RS-232", "Console", "AUX", "Aux"],
  roll:    ["RS 232", "RS232", "RS-232", "Console", "AUX", "Aux"],
  serial:  ["Serial0/0/0", "Serial0/0/1", "Serial0/1/0", "Serial0/1/1",
            "Serial0/2/0", "Serial0/2/1", "Serial0/3/0", "Serial0/3/1"],
  usb:     ["USB", "USB0", "USB1"],
  coaxial: ["Coaxial", "Coaxial0"],
};

var EXTRA_LINK_CODES = { fiber: [8117] };

addLink = function (
  device1Name,
  device1Interface,
  device2Name,
  device2Interface,
  linkType
) {
  try {
    var workspace = ipc
      .appWindow()
      .getActiveWorkspace()
      .getLogicalWorkspace();

    var candidates;
    if (linkType === "auto") {
      candidates = autoLinkCandidates(
        device1Name, device1Interface, device2Name, device2Interface
      );
    } else {
      if (allLinkTypes[linkType] === undefined) {
        return {
          success: false,
          error: "Unknown link type: " + linkType,
        };
      }
      candidates = [linkType];
    }

    var result = false;
    var usedType = null;
    var usedPort1 = device1Interface;
    var usedPort2 = device2Interface;
    outer:
    for (var i = 0; i < candidates.length; i++) {
      var pool = HIDDEN_PORT_NAMES[candidates[i]] || [];
      var names1 = [device1Interface].concat(pool);
      var names2 = [device2Interface].concat(pool);
      for (var a = 0; a < names1.length; a++) {
        for (var b = 0; b < names2.length; b++) {
          var codes = [allLinkTypes[candidates[i]]].concat(EXTRA_LINK_CODES[candidates[i]] || []);
          for (var k = 0; k < codes.length && result !== true; k++) {
            try {
              result = workspace.createLink(
                device1Name, names1[a],
                device2Name, names2[b],
                codes[k]
              );
            } catch (e) {
              result = false;
            }
          }
          if (result === true) {
            usedType = candidates[i];
            usedPort1 = names1[a];
            usedPort2 = names2[b];
            break outer;
          }
        }
      }
    }

    if (result != true) {
      var hint = ". Check that both ports exist and match the cable type.";
      if (linkType === "console" || linkType === "roll") {
        hint = ". Console cables use the hidden \"RS 232\" (PC) and \"Console\" (router) ports. Both were already tried by name. If this still fails, connect the cable by hand in Packet Tracer.";
      } else if (linkType === "serial") {
        hint = ". Serial links need a serial module on both devices: install one with addModule first (for example WIC-2T or HWIC-2T in slot \"0/0\"), then use the Serial0/x/y ports it adds. Serial0/x/y port names were already tried.";
      }
      return {
        success: false,
        error: "Failed to create link between " + device1Name + ":" + device1Interface + " and " + device2Name + ":" + device2Interface + hint,
      };
    }

    return {
      success: true,
      message:
        "Link created between " + device1Name + ":" + usedPort1 +
        " and " + device2Name + ":" + usedPort2 +
        (linkType === "auto" ? " (auto -> " + usedType + ")" : ""),
    };
  } catch (error) {
    return fail("Error creating link", error);
  }
};

function findPort(device, pattern) {
  var count = device.getPortCount();
  for (var i = 0; i < count; i++) {
    var port = device.getPortAt(i);
    if (port && pattern.test(String(port.getName()))) return port;
  }
  return null;
}

function wiredHostPort(device) {
  return findPort(device, /^(Fast|Gigabit)?Ethernet\d+$/);
}

function wirelessPort(device) {
  return findPort(device, /^Wireless/);
}

configurePcIp = function (
  deviceName,
  dhcpEnabled,
  ipaddress,
  subnetMask,
  defaultGateway,
  dnsServer
) {
  try {
    var device = ipc.network().getDevice(deviceName);

    if (!device) {
      return {
        success: false,
        error: "Device " + deviceName + " not found",
      };
    }

    var wireless = wirelessPort(device);
    var port = wiredHostPort(device) || wireless;

    if (!port) {
      return {
        success: false,
        error: "No PC network port found on " + deviceName +
          ". Use configureIosDevice for routers and switches.",
      };
    }

    if (dhcpEnabled !== undefined && dhcpEnabled !== null) {
      if (port === wireless) port.setDhcpClientFlag(dhcpEnabled);
      else device.setDhcpFlag(dhcpEnabled);
    }
    if (ipaddress && subnetMask) port.setIpSubnetMask(ipaddress, subnetMask);
    if (defaultGateway) port.setDefaultGateway(defaultGateway);
    if (dnsServer) port.setDnsServerIp(dnsServer);

    return {
      success: true,
      message: "IP configuration applied to " + deviceName,
    };
  } catch (error) {
    return fail("Error configuring PC IP", error);
  }
};

// ---------------------------------------------------------------------------
// IOS console session.
//
// Commands are typed into the device's console line, the same way a person
// would. Unlike Device.enterCommand(cmd, mode), this records them in PT's
// command log and makes their output readable.
//
// Console calls return at once for ordinary commands. Slow ones (ping,
// traceroute) keep printing afterwards, so the work is split into steps the
// server drives: prepare -> send -> (read until done) -> send ... -> finish.
// ---------------------------------------------------------------------------

// Commands that only exist in exec mode. From config mode they are run
// with "do" so the session never has to leave config mode.
var IOS_EXEC_WORDS = {
  show: 1, ping: 1, traceroute: 1, write: 1, copy: 1, clear: 1,
  debug: 1, undebug: 1, dir: 1, reload: 1,
};

function iosText(value) {
  return value === null || value === undefined ? "" : String(value);
}

function iosTrimRight(text) {
  return text.replace(/\s+$/, "");
}

function iosIsConfigPrompt(prompt) {
  return /\(config[^)]*\)#\s*$/.test(prompt);
}

// True once the command has finished: ignoring trailing blank lines and
// syslog lines such as "%LINK-5-CHANGED: ...", the last line is the prompt.
function iosOutputDone(output, prompt) {
  var want = iosTrimRight(prompt).replace(/^\s+/, "");
  if (!want || !/[>#]$/.test(want)) return false;
  var lines = output.split("\n");
  for (var i = lines.length - 1; i >= 0; i--) {
    var line = lines[i].replace(/^\s+|\s+$/g, "");
    if (!line) continue;
    if (/^%[A-Z0-9_]+-\d+-[A-Z0-9_]+:/.test(line)) continue;
    return line === want;
  }
  return false;
}

// Drop the echoed command and the trailing prompt from console output.
function iosCleanOutput(output, sentLine, prompt) {
  var text = output.replace(/\r/g, "")
    .replace(/[ \t]*(--More--|<--- More --->)[ \t]*[\b ]*/g, "");
  var echo = iosTrimRight(sentLine);
  if (echo && text.indexOf(echo) === 0) text = text.slice(echo.length);
  var lines = text.split("\n");
  var want = iosTrimRight(prompt).replace(/^\s+/, "");
  for (var i = lines.length - 1; i >= 0; i--) {
    var line = lines[i].replace(/^\s+|\s+$/g, "");
    if (!line) { lines.splice(i, 1); continue; }
    if (want && line === want) { lines.splice(i, 1); break; }
    if (/^%[A-Z0-9_]+-\d+-[A-Z0-9_]+:/.test(line)) continue;
    break;
  }
  return lines.join("\n").replace(/^\n+/, "").replace(/\s+$/, "");
}

// Console text from the echo of `sentLine` onwards. PT trims the start of
// a console's buffer once it grows past roughly 9,000 characters, so a
// remembered length cannot be trusted; find the echoed command instead
// (the prompt followed by what was typed). `found` is false when even the
// echo has been trimmed away, in which case the whole buffer is returned.
function consoleOutputSince(cli, promptBefore, sentLine) {
  var full = iosText(cli.getOutput());
  var prompt = iosText(promptBefore);
  var at = full.lastIndexOf(prompt + sentLine);
  if (at >= 0) return { text: full.slice(at + prompt.length), found: true };
  var trimmedPrompt = iosTrimRight(prompt);
  at = full.lastIndexOf(trimmedPrompt + sentLine);
  if (at >= 0) return { text: full.slice(at + trimmedPrompt.length), found: true };
  return { text: full, found: false };
}

// Long output pauses at "--More--". Press space until it stops pausing and
// return everything printed since the command was typed.
function iosReadPaged(cli, promptBefore, sentLine) {
  var since = consoleOutputSince(cli, promptBefore, sentLine);
  for (var page = 0; page < 400 && /(--More--|<--- More --->)\s*$/.test(since.text); page++) {
    cli.enterChar(32, 0);
    since = consoleOutputSince(cli, promptBefore, sentLine);
  }
  return since;
}

// IOS reports a refused command on a line starting with "% ".
function iosRejected(output) {
  return /(^|\n)(% |ERROR: )/.test(output);
}

function iosOpen(deviceName) {
  var device = ipc.network().getDevice(deviceName);
  if (!device) return { error: "Device " + deviceName + " not found" };
  var cli = device.getCommandLine ? device.getCommandLine() : null;
  if (!cli && device.getConsoleLine) cli = device.getConsoleLine();
  if (!cli) return { error: "Device " + deviceName + " has no console" };
  return { device: device, cli: cli };
}

// Wake the console and bring it to global config mode.
function iosPrepare(deviceName) {
  var opened = iosOpen(deviceName);
  if (opened.error) return { success: false, error: opened.error };
  var device = opened.device;
  var cli = opened.cli;

  ensureCommandLogEnabled();
  try { if (device.skipBoot) device.skipBoot(); } catch (e) {}
  if (device.getType() === ASA_TYPE && device.isBooting()) {
    return {
      success: false,
      booting: true,
      error: deviceName + " is still starting up. Try again in a few seconds.",
    };
  }

  var triedBlankPassword = false;
  for (var step = 0; step < 12; step++) {
    var prompt = iosText(cli.getPrompt());
    var mode = iosText(cli.getMode());

    if (/^[A-Za-z]:\\/.test(prompt)) {
      return {
        success: false,
        error: deviceName + " is not an IOS device. Use runPcCommand for PCs, laptops and servers.",
      };
    }
    if (/password/i.test(prompt)) {
      if (device.getType() === ASA_TYPE && !triedBlankPassword) {
        triedBlankPassword = true;
        cli.enterCommand("");
        continue;
      }
      cli.enterChar(3, 0);
      return {
        success: false,
        error: deviceName + " is asking for a password, so the console could not reach config mode.",
      };
    }
    if (/\[yes\/no\]/i.test(prompt)) { cli.enterCommand("no"); continue; }
    if (mode === "logout" || !prompt) { cli.enterCommand(""); continue; }
    if (iosIsConfigPrompt(prompt)) {
      if (mode === "global") return { success: true, prompt: prompt };
      cli.enterCommand("end");
      continue;
    }
    if (/>\s*$/.test(prompt)) { cli.enterCommand("enable"); continue; }
    if (/#\s*$/.test(prompt)) {
      cli.enterCommand("configure terminal");
      continue;
    }
    // Unknown prompt (a confirmation, a paused command...): cancel it.
    cli.enterChar(3, 0);
  }
  return {
    success: false,
    error: "Could not reach config mode on " + deviceName +
      " (console prompt: \"" + iosText(cli.getPrompt()) + "\")",
  };
}

// Run commands[start..] until the end, or until one is still printing.
function iosSend(deviceName, commands, start) {
  var opened = iosOpen(deviceName);
  if (opened.error) return { success: false, error: opened.error };
  var cli = opened.cli;
  var results = [];

  for (var i = start || 0; i < commands.length; i++) {
    var command = iosText(commands[i]).replace(/^\s+|\s+$/g, "");
    if (!command) continue;

    var promptBefore = iosText(cli.getPrompt());
    var inConfig = iosIsConfigPrompt(promptBefore);
    var firstWord = command.split(/\s+/)[0].toLowerCase();

    // The session is already in config mode, so these would only be
    // rejected. Models habitually send them first.
    if (inConfig && (/^en(a(b(l(e)?)?)?)?$/.test(command) ||
                     /^conf(i(g(u(r(e)?)?)?)?)?\s+t(e(r(m(i(n(a(l)?)?)?)?)?)?)?$/.test(command))) {
      results.push({ index: i, command: command, output: "", skipped: "already in config mode" });
      continue;
    }

    var line = command;
    if (inConfig && IOS_EXEC_WORDS[firstWord] && opened.device.getType() !== ASA_TYPE) {
      line = "do " + command;
    }

    cli.enterCommand(line);
    var since = iosReadPaged(cli, promptBefore, line);
    var prompt = iosText(cli.getPrompt());

    if (!iosOutputDone(since.text, prompt)) {
      return {
        success: true,
        results: results,
        pending: { index: i, command: command, sent: line, promptBefore: promptBefore },
      };
    }
    var cleaned = iosCleanOutput(since.text, line, prompt);
    var entry = { index: i, command: command, output: cleaned, prompt: prompt };
    if (!since.found) entry.truncated = true;
    if (iosRejected(cleaned)) entry.rejected = true;
    results.push(entry);
  }
  return { success: true, results: results, pending: null };
}

// Output so far of a command that was still running when iosSend returned.
function iosRead(deviceName, pending) {
  var opened = iosOpen(deviceName);
  if (opened.error) return { success: false, error: opened.error };
  var cli = opened.cli;
  var info = pending || {};
  var sentLine = iosText(info.sent);
  var since = iosReadPaged(cli, iosText(info.promptBefore), sentLine);
  var prompt = iosText(cli.getPrompt());
  var done = iosOutputDone(since.text, prompt);
  var cleaned = iosCleanOutput(since.text, sentLine, done ? prompt : "");
  return {
    success: true,
    done: done,
    output: cleaned,
    prompt: prompt,
    truncated: !since.found,
    rejected: iosRejected(cleaned),
  };
}

// Stop a command that is still running (Ctrl+Shift+6, then Ctrl+C).
function iosAbort(deviceName) {
  var opened = iosOpen(deviceName);
  if (opened.error) return { success: false, error: opened.error };
  try { opened.cli.enterChar(30, 0); } catch (e) {}
  try { opened.cli.enterChar(3, 0); } catch (e2) {}
  return { success: true, prompt: iosText(opened.cli.getPrompt()) };
}

// Leave config mode and optionally save the running config.
function iosFinish(deviceName, save) {
  var opened = iosOpen(deviceName);
  if (opened.error) return { success: false, error: opened.error };
  var cli = opened.cli;
  if (iosIsConfigPrompt(iosText(cli.getPrompt()))) cli.enterCommand("end");
  var saved = false;
  var saveOutput = "";
  if (save !== false && /#\s*$/.test(iosText(cli.getPrompt()))) {
    var promptBefore = iosText(cli.getPrompt());
    cli.enterCommand("write memory");
    saveOutput = iosCleanOutput(
      consoleOutputSince(cli, promptBefore, "write memory").text,
      "write memory", iosText(cli.getPrompt())
    );
    saved = /\[OK\]/.test(saveOutput);
  }
  return { success: true, saved: saved, saveOutput: saveOutput, prompt: iosText(cli.getPrompt()) };
}

// Single entry point used by the server; request.op picks the step.
iosSession = function (deviceName, request) {
  try {
    var req = request || {};
    if (req.op === "prepare") return iosPrepare(deviceName);
    if (req.op === "send") return iosSend(deviceName, req.commands || [], req.start || 0);
    if (req.op === "read") return iosRead(deviceName, req.pending);
    if (req.op === "abort") return iosAbort(deviceName);
    if (req.op === "finish") return iosFinish(deviceName, req.save);
    return { success: false, error: "Unknown iosSession op: " + req.op };
  } catch (error) {
    return fail("IOS console error", error);
  }
};

// One-call form: prepare, run every command, finish. A command that is
// still printing when the call returns (ping, traceroute) is reported as
// incomplete; the server uses iosSession instead so it can wait for those.
configureIosDevice = function (deviceName, commands, save) {
  try {
    var prepared = iosPrepare(deviceName);
    if (!prepared.success) return prepared;

    var list = Array.isArray(commands) ? commands : iosText(commands).split("\n");
    var results = [];
    var start = 0;
    while (start < list.length) {
      var sent = iosSend(deviceName, list, start);
      if (!sent.success) return sent;
      results = results.concat(sent.results);
      if (!sent.pending) break;
      var partial = iosRead(deviceName, sent.pending);
      results.push({
        index: sent.pending.index,
        command: sent.pending.command,
        output: partial.output,
        incomplete: !partial.done,
      });
      if (!partial.done) iosAbort(deviceName);
      start = sent.pending.index + 1;
    }

    var finished = iosFinish(deviceName, save);
    return iosSummary(deviceName, results, finished);
  } catch (error) {
    return fail("Error configuring IOS device", error);
  }
};

function iosSummary(deviceName, results, finished) {
  var rejected = 0;
  var ran = 0;
  for (var i = 0; i < results.length; i++) {
    if (results[i].skipped) continue;
    ran++;
    if (results[i].rejected) rejected++;
  }
  var summary = {
    success: rejected === 0,
    message: ran + " command(s) run on " + deviceName +
      (rejected ? ", " + rejected + " rejected by IOS" : "") +
      (finished && finished.saved ? "; configuration saved" : ""),
    results: results,
    saved: !!(finished && finished.saved),
  };
  if (rejected) {
    summary.error = rejected + " of " + ran + " command(s) were rejected by IOS. See results[].output for the reason." +
      (rejected < ran ? " The other commands were applied." : "");
  }
  return summary;
}

// PC Command Prompt support. Commands like `ping` run asynchronously for
// several seconds while runCode calls are synchronous, so the work is
// split: startPcCommand() snapshots the current output length and issues
// the command, readPcOutput() reports output grown since that baseline.
var pcCommandBaselines = {};

startPcCommand = function (deviceName, command) {
  try {
    var device = ipc.network().getDevice(deviceName);
    if (!device) {
      return { success: false, error: "Device " + deviceName + " not found" };
    }
    var cli = device.getCommandLine ? device.getCommandLine() : null;
    if (!cli) {
      return {
        success: false,
        error: "Device " + deviceName + " has no command line (PC/Laptop/Server only)",
      };
    }
    var base = 0;
    try {
      var out = cli.getOutput();
      if (out) base = String(out).length;
    } catch (e) {}
    var promptBefore = "";
    try { promptBefore = String(cli.getPrompt ? (cli.getPrompt() || "") : ""); } catch (e1) {}
    pcCommandBaselines[deviceName] = {
      base: base, promptBefore: promptBefore, command: String(command),
    };
    cli.enterCommand(command);
    return { success: true, baseline: base };
  } catch (error) {
    return fail("Error starting PC command", error);
  }
};

readPcOutput = function (deviceName) {
  try {
    var device = ipc.network().getDevice(deviceName);
    if (!device) {
      return { success: false, error: "Device " + deviceName + " not found" };
    }
    var cli = device.getCommandLine ? device.getCommandLine() : null;
    if (!cli) {
      return {
        success: false,
        error: "Device " + deviceName + " has no command line",
      };
    }
    var full = "";
    try { full = String(cli.getOutput() || ""); } catch (e) {}
    // Long output (e.g. "ipconfig /all") pauses at "--More--". Page through
    // it, otherwise the command never finishes and the next command's
    // first character is swallowed as the keypress.
    try {
      for (var page = 0; page < 200 && /--More--\s*$/.test(full); page++) {
        cli.enterChar(32, 0);
        full = String(cli.getOutput() || "");
      }
    } catch (e3) {}
    // PT trims the start of the buffer when it grows large, so prefer
    // finding the echoed command over the remembered length.
    var mark = pcCommandBaselines[deviceName] || { base: 0 };
    var output;
    var echo = mark.command ? (mark.promptBefore || "") + mark.command : "";
    var at = echo ? full.lastIndexOf(echo) : -1;
    if (at >= 0) {
      output = full.slice(at + (mark.promptBefore || "").length);
    } else {
      output = full.length >= mark.base ? full.slice(mark.base) : full;
    }
    var prompt = "";
    try { prompt = String(cli.getPrompt ? (cli.getPrompt() || "") : ""); } catch (e2) {}
    return {
      success: true,
      output: output.replace(/[ \t]*--More--[ \t]*[\b ]*/g, ""),
      prompt: prompt,
    };
  } catch (error) {
    return fail("Error reading PC output", error);
  }
};

function allCables() {
  var cables = [];
  var count = ipc.network().getLinkCount();
  for (var i = 0; i < count; i++) {
    var link = ipc.network().getLinkAt(i);
    if (link && link.getPort1 && link.getPort2) cables.push(link);
  }
  return cables;
}

getNetwork = function () {
  try {
    var deviceCount = ipc.network().getDeviceCount();
    var devices = [];
    var connections = [];

    // Pass 1: collect in_use ports, keyed by owner + port name. Bare port
    // names collide across devices (every PC has "FastEthernet0").
    var inUseSet = {};
    var cables = allCables();
    for (var li = 0; li < cables.length; li++) {
      var link = cables[li];
      var p1 = link.getPort1();
      var p2 = link.getPort2();
      if (p1) inUseSet[portOwnerKey(p1)] = true;
      if (p2) inUseSet[portOwnerKey(p2)] = true;
    }

    // Pass 2: devices + interfaces, and a portName -> deviceName map for
    // Pass 3. Hidden ports (Console, "RS 232", WIC serials...) are never
    // enumerated here — Pass 3 merges them from live connections.
    var portOwner = {};
    var deviceIndex = {};
    var ifNameSets = {};
    for (var i = 0; i < deviceCount; i++) {
      var device = ipc.network().getDeviceAt(i);
      if (HIDDEN_DEVICE_TYPES[device.getType()]) continue;
      var deviceName = device.getName();

      var interfaces = [];
      var ifSet = {};
      var portCount = device.getPortCount();
      for (var j = 0; j < portCount; j++) {
        var port = device.getPortAt(j);
        if (port) {
          var pname = port.getName();
          portOwner[pname] = deviceName;
          ifSet[pname] = true;
          var busy = inUseSet[deviceName + "|" + pname] === true
            || inUseSet["|" + pname] === true;
          interfaces.push(interfaceEntry(pname, busy, port));
        }
      }

      deviceIndex[deviceName] = devices.length;
      ifNameSets[deviceName] = ifSet;
      devices.push({
        name: deviceName,
        model: device.getModel(),
        type: device.getType(),
        x: Math.round(device.getCenterXCoordinate()),
        y: Math.round(device.getCenterYCoordinate()),
        interfaces: interfaces,
      });
    }

    // Pass 3: connections — resolve each endpoint's owner via
    // Port.getOwnerDevice() (name-only lookup collides across devices).
    // Hidden ports surface here, so add them to the device's interface
    // list marked in_use.
    for (var k = 0; k < cables.length; k++) {
      var lnk = cables[k];
      var port1 = lnk.getPort1();
      var port2 = lnk.getPort2();
      var device1Name = portOwnerName(port1, portOwner);
      var device2Name = portOwnerName(port2, portOwner);
      if (device1Name && device2Name) {
        var n1 = port1.getName();
        var n2 = port2.getName();
        var s1 = portState(port1);
        var s2 = portState(port2);
        connections.push({
          from: device1Name,
          fromInterface: n1,
          to: device2Name,
          toInterface: n2,
          type: lnk.getConnectionType(),
          up: s1.portUp === true && s1.protocolUp === true
            && s2.portUp === true && s2.protocolUp === true,
        });
        if (ifNameSets[device1Name] && !ifNameSets[device1Name][n1]) {
          devices[deviceIndex[device1Name]].interfaces.push(
            interfaceEntry(n1, true, port1));
          ifNameSets[device1Name][n1] = true;
        }
        if (ifNameSets[device2Name] && !ifNameSets[device2Name][n2]) {
          devices[deviceIndex[device2Name]].interfaces.push(
            interfaceEntry(n2, true, port2));
          ifNameSets[device2Name][n2] = true;
        }
      }
    }

    return {
      success: true,
      result: {
        deviceCount: devices.length,
        connectionCount: connections.length,
        devices: devices,
        connections: connections,
      },
    };
  } catch (error) {
    return fail("", error);
  }
};

getDeviceInfo = function (deviceName) {
  try {
    var net = getNetwork();
    if (!net || !net.success) {
      return net || { success: false, error: "getNetwork failed" };
    }
    var devices = net.result.devices;
    var connections = net.result.connections;
    for (var i = 0; i < devices.length; i++) {
      if (devices[i].name === deviceName) {
        var related = [];
        for (var j = 0; j < connections.length; j++) {
          var c = connections[j];
          if (c.from === deviceName || c.to === deviceName) related.push(c);
        }
        return {
          success: true,
          result: {
            device: devices[i],
            connections: related,
          },
        };
      }
    }
    return {
      success: false,
      error: "Device " + deviceName + " not found",
    };
  } catch (error) {
    return fail("Error getting device info", error);
  }
};

var BASE64_CHARS =
  "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

// The Script Module has no btoa, and getWorkspaceImage hands back an
// array-like of signed bytes (-119 for 0x89), hence the & 0xFF.
function bytesToBase64(bytes) {
  var n = bytes.length;
  var parts = [];
  for (var i = 0; i < n; i += 3) {
    var b0 = bytes[i] & 0xFF;
    var b1 = i + 1 < n ? bytes[i + 1] & 0xFF : 0;
    var b2 = i + 2 < n ? bytes[i + 2] & 0xFF : 0;
    var triple = (b0 << 16) | (b1 << 8) | b2;
    parts.push(
      BASE64_CHARS.charAt((triple >> 18) & 63) +
      BASE64_CHARS.charAt((triple >> 12) & 63) +
      (i + 1 < n ? BASE64_CHARS.charAt((triple >> 6) & 63) : "=") +
      (i + 2 < n ? BASE64_CHARS.charAt(triple & 63) : "=")
    );
  }
  return parts.join("");
}

var IMAGE_MIME_TYPES = { PNG: "image/png", JPG: "image/jpeg" };

getWorkspaceImage = function (format) {
  try {
    var fmt = String(format || "PNG").toUpperCase();
    if (fmt === "JPEG") fmt = "JPG";
    if (!IMAGE_MIME_TYPES[fmt]) {
      return { success: false, error: "Unsupported image format: " + format + " (use PNG or JPG)" };
    }
    var bytes = ipc.appWindow().getActiveWorkspace().getLogicalWorkspace()
      .getWorkspaceImage(fmt);
    if (!bytes || !bytes.length) {
      return { success: false, error: "Packet Tracer returned an empty workspace image" };
    }
    return {
      success: true,
      format: fmt,
      mimeType: IMAGE_MIME_TYPES[fmt],
      bytes: bytes.length,
      data: bytesToBase64(bytes),
    };
  } catch (error) {
    return fail("Error capturing workspace image", error);
  }
};

removeDevice = function (deviceNames) {
  try {
    var devicesToRemove = [];
    if (typeof deviceNames === "string") {
      devicesToRemove = [deviceNames];
    } else if (Array.isArray(deviceNames)) {
      devicesToRemove = deviceNames;
    } else {
      return {
        success: false,
        error:
          "Invalid input: provide a device name string or array of device names",
      };
    }

    var workspace = ipc.appWindow().getActiveWorkspace().getLogicalWorkspace();
    var results = [];
    var successCount = 0;
    var failCount = 0;

    for (var i = 0; i < devicesToRemove.length; i++) {
      var deviceName = devicesToRemove[i];
      var device = ipc.network().getDevice(deviceName);

      if (!device) {
        results.push({
          device: deviceName,
          success: false,
          error: "Device not found",
        });
        failCount++;
      } else {
        var result = workspace.removeDevice(deviceName);

        if (result === true) {
          results.push({
            device: deviceName,
            success: true,
            message: "Removed successfully",
          });
          successCount++;
        } else {
          results.push({
            device: deviceName,
            success: false,
            error: "Failed to remove",
          });
          failCount++;
        }
      }
    }

    return {
      success: failCount === 0,
      totalDevices: devicesToRemove.length,
      successCount: successCount,
      failCount: failCount,
      results: results,
    };
  } catch (error) {
    return fail("Error removing devices", error);
  }
};

setSimulationMode = function (toSimMode) {
  try {
    var sim = ipc.simulation();
    var current = sim.isSimulationMode();
    if (current === toSimMode) {
      return {
        success: true,
        message: "Already in " + (toSimMode ? "simulation" : "realtime") + " mode",
        mode: toSimMode ? "simulation" : "realtime",
      };
    }
    sim.setSimulationMode(toSimMode);
    return {
      success: true,
      message: "Switched to " + (toSimMode ? "simulation" : "realtime") + " mode",
      mode: toSimMode ? "simulation" : "realtime",
    };
  } catch (error) {
    return fail("Error setting simulation mode", error);
  }
};

getSimulationStatus = function () {
  try {
    var sim = ipc.simulation();
    var isSimMode = sim.isSimulationMode();
    var result = { mode: isSimMode ? "simulation" : "realtime" };
    if (isSimMode) {
      result.currentTime = sim.getCurrentSimTime();
      result.frameCount = sim.getFrameInstanceCount();
      result.currentFrameIndex = sim.getCurrentFrameInstanceIndex();
    }
    return { success: true, result: result };
  } catch (error) {
    return fail("Error getting simulation status", error);
  }
};

stepSimulation = function (direction, steps) {
  try {
    var sim = ipc.simulation();
    if (!sim.isSimulationMode()) {
      return {
        success: false,
        error: "Not in simulation mode. Call setSimulationMode(true) first.",
      };
    }
    if (direction === "reset") {
      sim.resetSimulation();
      return { success: true, message: "Simulation reset" };
    }
    var n = steps && steps >= 1 ? Math.min(steps, 100) : 1;
    for (var i = 0; i < n; i++) {
      if (direction === "forward") {
        sim.forward();
      } else if (direction === "backward") {
        sim.backward();
      } else {
        return { success: false, error: "Unknown direction: " + direction };
      }
    }
    return {
      success: true,
      message: direction + " " + n + " step(s)",
      currentTime: sim.getCurrentSimTime(),
      frameCount: sim.getFrameInstanceCount(),
    };
  } catch (error) {
    return fail("Error stepping simulation", error);
  }
};

sendPdu = function (sourceDevice, destinationDevice) {
  try {
    var sim = ipc.simulation();
    var modeEnabled = false;
    if (!sim.isSimulationMode()) {
      sim.setSimulationMode(true);
      modeEnabled = true;
    }
    if (!ipc.network().getDevice(sourceDevice)) {
      return { success: false, error: "Source device not found: " + sourceDevice };
    }
    if (!ipc.network().getDevice(destinationDevice)) {
      return { success: false, error: "Destination device not found: " + destinationDevice };
    }
    var errCode = ipc.appWindow().getUserCreatedPDU().addSimplePdu(sourceDevice, destinationDevice);
    // ADD_PDU_ERROR: 0 / falsy = success
    var errStr = String(errCode);
    if (errCode && errStr !== "0") {
      return { success: false, error: "PT rejected PDU (ADD_PDU_ERROR=" + errStr + ")" };
    }
    return {
      success: true,
      message: "ICMP PDU added from " + sourceDevice + " to " + destinationDevice,
      simulationModeEnabled: modeEnabled,
    };
  } catch (error) {
    return fail("Error sending PDU", error);
  }
};

renameDevice = function (deviceName, newName) {
  try {
    var device = ipc.network().getDevice(deviceName);
    if (!device) {
      return { success: false, error: "Device not found: " + deviceName };
    }
    device.setName(newName);
    return { success: true, message: "Renamed " + deviceName + " to " + newName };
  } catch (error) {
    return fail("Error renaming device", error);
  }
};

moveDevice = function (deviceName, x, y) {
  try {
    var device = ipc.network().getDevice(deviceName);
    if (!device) {
      return { success: false, error: "Device not found: " + deviceName };
    }
    device.moveToLocationCentered(x, y);
    return {
      success: true,
      message: "Moved " + deviceName + " to (" + x + ", " + y + ")",
    };
  } catch (error) {
    return fail("Error moving device", error);
  }
};

// Maps both numeric and C++ enum-string forms of eTrafficType to readable names.
// PT's JS host may expose the enum as "0" or as "eTrafficType_Icmp" — handle both.
var TRAFFIC_TYPE_NAMES = {
  "0": "ICMP",  "eTrafficType_Icmp": "ICMP",
  "1": "TCP",   "eTrafficType_Tcp": "TCP",
  "2": "UDP",   "eTrafficType_Udp": "UDP",
  "3": "RIPv1", "eTrafficType_RipV1": "RIPv1",
  "4": "RIPv2", "eTrafficType_RipV2": "RIPv2",
  "5": "ARP",   "eTrafficType_Arp": "ARP",
  "6": "CDP",   "eTrafficType_Cdp": "CDP",
  "7": "DHCP",  "eTrafficType_Dhcp": "DHCP",
  "11": "STP",  "eTrafficType_Stp": "STP",
  "12": "OSPF", "eTrafficType_Ospf": "OSPF",
  "13": "DTP",  "eTrafficType_Dtp": "DTP",
  "17": "HTTP", "eTrafficType_Http": "HTTP",
  "18": "HTTPS","eTrafficType_Https": "HTTPS",
  "19": "DNS",  "eTrafficType_Dns": "DNS",
  "36": "BGP",  "eTrafficType_Bgp": "BGP",
  "1000": "Custom", "eTrafficType_Custom": "Custom",
};

function frameStatus(frame) {
  if (frame.isFrameAccepted()) return "accepted";
  if (frame.isFrameDropped()) return "dropped";
  if (frame.isFrameNotForwarded()) return "not_forwarded";
  if (frame.isFrameUnexpected()) return "unexpected";
  if (frame.isFrameCollidedOnLink() || frame.isFrameCollidedAtDevice()) return "collision";
  if (frame.isFrameBuffered()) return "buffered";
  if (frame.isFrameOnTransit()) return "in_transit";
  if (frame.isFrameSent()) return "sent";
  return "unknown";
}

function frameReasons(frame) {
  var reasons = [];
  var count = frame.getFlowChartNodeCount();
  for (var i = 0; i < count; i++) {
    var text = iosText(frame.getDecisionAt(i)).replace(/^\s+|\s+$/g, "");
    if (text) reasons.push(text);
  }
  return reasons;
}

function describeHop(frame) {
  var rawType = String(frame.getUserTrafficType());
  var device = frame.getDevice();
  var previous = frame.getPreviousDevice();
  var inPort = frame.getInPort();
  var hop = {
    device: device ? device.getName() : "",
    protocol: TRAFFIC_TYPE_NAMES[rawType] || rawType,
    status: frameStatus(frame),
    reasons: frameReasons(frame),
  };
  if (previous) hop.from = previous.getName();
  if (inPort) hop.inPort = inPort.getName();
  if (frame.getOutPortCount() > 0) hop.outPort = frame.getOutPort(0).getName();
  return hop;
}

function tracePingStart(source, destination) {
  var sim = ipc.simulation();
  var names = [source, destination];
  for (var i = 0; i < names.length; i++) {
    if (!ipc.network().getDevice(names[i])) {
      return { success: false, error: "Device not found: " + names[i] };
    }
  }
  var pdus = ipc.appWindow().getUserCreatedPDU();
  var wasSimulation = sim.isSimulationMode();
  sim.setSimulationMode(false);
  pdus.newScenarioBtn_clicked();
  var error = "";
  try {
    sim.setSimulationMode(true);
    var code = String(pdus.addSimplePdu(source, destination) || 0);
    if (code !== "0") error = "PT rejected the ping (ADD_PDU_ERROR=" + code + ")";
  } catch (e) {
    error = "PT could not send the ping: " + e;
  }
  if (error) {
    tracePingFinish(wasSimulation);
    return { success: false, error: error };
  }
  return { success: true, wasSimulation: wasSimulation };
}

function tracePingStep(steps) {
  var sim = ipc.simulation();
  for (var i = 0; i < steps; i++) sim.forward();
  var hops = [];
  for (var j = 0; j < sim.getFrameInstanceCount(); j++) {
    var frame = sim.getFrameInstanceAt(j);
    if (!frame) continue;
    var hop = describeHop(frame);
    if (hop.protocol === "ICMP" || hop.protocol === "ARP") hops.push(hop);
  }
  return { success: true, hops: hops };
}

function tracePingFinish(wasSimulation) {
  var sim = ipc.simulation();
  sim.setSimulationMode(false);
  ipc.appWindow().getUserCreatedPDU().deleteScenarioBtn_clicked();
  if (wasSimulation) sim.setSimulationMode(true);
  return { success: true };
}

tracePing = function (request) {
  try {
    var req = request || {};
    if (req.op === "start") return tracePingStart(req.source, req.destination);
    if (req.op === "step") return tracePingStep(req.steps);
    if (req.op === "finish") return tracePingFinish(req.wasSimulation);
    if (req.op === "pause" || req.op === "resend") {
      ipc.simulation().setSimulationMode(req.op === "resend");
      return { success: true };
    }
    return { success: false, error: "Unknown tracePing op: " + req.op };
  } catch (error) {
    return fail("Error tracing ping", error);
  }
};

var DRAWING_COLORS = {
  blue: [0, 123, 255],
  green: [40, 167, 69],
  red: [220, 53, 69],
  orange: [253, 126, 20],
  purple: [111, 66, 193],
  gray: [108, 117, 125],
};

function lineScale(canvas) {
  var span = 1000;
  var id = canvas.drawLine(0, 0, span, span, canvas.getIncNoteZOrder(), 1, 255, 255, 255);
  var at = canvas.getLineItemData(id);
  canvas.removeCanvasItem(id);
  var x = Number(at[0]);
  var y = Number(at[1]);
  var perX = (Number(at[2]) - x) / span || 1;
  var perY = (Number(at[3]) - y) / span || 1;
  return {
    x: function (value) { return Math.round((value - x) / perX); },
    y: function (value) { return Math.round((value - y) / perY); },
  };
}

function logicalCanvas() {
  return ipc.appWindow().getActiveWorkspace().getLogicalWorkspace();
}

addNote = function (text, x, y) {
  try {
    var canvas = logicalCanvas();
    var id = String(canvas.addNote(x, y, canvas.getIncNoteZOrder(), text));
    return { success: true, ids: [id] };
  } catch (error) {
    return fail("Error adding note", error);
  }
};

drawZone = function (label, deviceNames, color) {
  try {
    var rgb = DRAWING_COLORS[color || "blue"];
    if (!rgb) return { success: false, error: "Unknown color: " + color };
    if (!deviceNames || !deviceNames.length) {
      return { success: false, error: "deviceNames is empty" };
    }
    var xs = [];
    var ys = [];
    for (var i = 0; i < deviceNames.length; i++) {
      var device = ipc.network().getDevice(deviceNames[i]);
      if (!device) return { success: false, error: "Device not found: " + deviceNames[i] };
      xs.push(device.getCenterXCoordinate());
      ys.push(device.getCenterYCoordinate());
    }
    var left = Math.round(Math.min.apply(null, xs)) - 60;
    var right = Math.round(Math.max.apply(null, xs)) + 60;
    var top = Math.round(Math.min.apply(null, ys)) - 60;
    var bottom = Math.round(Math.max.apply(null, ys)) + 60;
    var sides = [
      [left, top, right, top],
      [right, top, right, bottom],
      [right, bottom, left, bottom],
      [left, bottom, left, top],
    ];
    var canvas = logicalCanvas();
    var scale = lineScale(canvas);
    var ids = [];
    for (var s = 0; s < sides.length; s++) {
      var side = sides[s];
      ids.push(String(canvas.drawLine(
        scale.x(side[0]), scale.y(side[1]), scale.x(side[2]), scale.y(side[3]),
        canvas.getIncNoteZOrder(), 3, rgb[0], rgb[1], rgb[2]
      )));
    }
    ids.push(String(canvas.addNote(left + 8, top + 6, canvas.getIncNoteZOrder(), label)));
    return { success: true, ids: ids };
  } catch (error) {
    return fail("Error drawing zone", error);
  }
};

removeDrawings = function (ids) {
  try {
    var canvas = logicalCanvas();
    var removed = [];
    var notFound = [];
    for (var i = 0; i < ids.length; i++) {
      (canvas.removeCanvasItem(ids[i]) ? removed : notFound).push(ids[i]);
    }
    return { success: notFound.length === 0, removed: removed, notFound: notFound };
  } catch (error) {
    return fail("Error removing drawings", error);
  }
};

var IDLE_PROGRAMS = { 36: "Blink (JavaScript)", 37: "Blink (Python)" };

function startedPrograms(device) {
  var log = iosText(device.getProgrammingSerialOutputs());
  var starts = log.match(/^Starting .+ \((JavaScript|Python)\)\.\.\.$/gm) || [];
  var names = [];
  for (var i = starts.length - 1; i >= 0; i--) {
    names.push(starts[i].slice("Starting ".length, -3));
  }
  return names;
}

function prepareProgram(device) {
  var names = startedPrograms(device);
  var project = names.filter(function (name) { return device.isProjectRunning(name); })[0];
  var started = false;
  if (!project) {
    project = names[0] || IDLE_PROGRAMS[device.getType()] || "";
    started = !!project && device.runProject(project, "") === true;
    if (!started) {
      return { success: false, error: device.getName() + " has no running program" };
    }
  }
  return {
    success: true,
    project: project,
    language: /\(Python\)$/.test(project) ? "Python" : "JavaScript",
    started: started,
  };
}

function runInProgram(device, project, code) {
  if (/\bReal(HTTP|WS|TCP|UDP)/.test(code) && !ipc.options().isExternalNetworkAccessEnabled()) {
    return {
      success: false,
      error: "This code uses the real network, which is switched off. Ask the user, then call setInternetAccess.",
    };
  }
  var since = iosText(device.getProgrammingSerialOutputs()).length;
  if (device.runCodeInProject(project, code) !== true) {
    return { success: false, error: "Packet Tracer refused to run code on " + device.getName() };
  }
  return { success: true, since: since };
}

deviceProgram = function (deviceName, request) {
  try {
    var req = request || {};
    var device = ipc.network().getDevice(deviceName);
    if (!device) return { success: false, error: "Device not found: " + deviceName };
    if (!device.runCodeInProject) {
      return {
        success: false,
        error: deviceName + " cannot run programs. Use an SBC-PT, an MCU-PT or a smart device such as Light.",
      };
    }
    if (req.op === "prepare") return prepareProgram(device);
    if (req.op === "run") return runInProgram(device, req.project, iosText(req.code));
    if (req.op === "read") {
      var log = iosText(device.getProgrammingSerialOutputs());
      return { success: true, output: log.length < req.since ? log : log.slice(req.since) };
    }
    return { success: false, error: "Unknown deviceProgram op: " + req.op };
  } catch (error) {
    return fail("Error running device code", error);
  }
};

setInternetAccess = function (enabled) {
  try {
    var options = ipc.options();
    var before = options.isExternalNetworkAccessEnabled();
    options.setEnableExternalNetworkAccess(enabled === true);
    return {
      success: true,
      enabled: options.isExternalNetworkAccessEnabled(),
      wasEnabled: before,
    };
  } catch (error) {
    return fail("Error changing internet access", error);
  }
};

getPduResults = function (types) {
  try {
    var sim = ipc.simulation();
    if (!sim.isSimulationMode()) {
      return { success: false, error: "Not in simulation mode. Call setSimulationMode(true) first." };
    }

    var typeFilter = null;
    if (Array.isArray(types) && types.length > 0) {
      typeFilter = {};
      for (var t = 0; t < types.length; t++) typeFilter[types[t].toUpperCase()] = true;
    }

    var total = sim.getFrameInstanceCount();
    var frames = [];
    for (var i = 0; i < total; i++) {
      var fi = sim.getFrameInstanceAt(i);
      if (!fi) continue;

      var rawType = String(fi.getUserTrafficType());
      var typeName = TRAFFIC_TYPE_NAMES[rawType] || rawType;

      if (typeFilter && !typeFilter[typeName.toUpperCase()]) continue;

      frames.push({
        index: i,
        source: fi.getSourceString(),
        destination: fi.getDestinationString(),
        trafficType: typeName,
        status: frameStatus(fi),
      });
    }
    return {
      success: true,
      result: { totalFrames: total, shown: frames.length, frames: frames },
    };
  } catch (error) {
    return fail("Error getting PDU results", error);
  }
};

getCommandLog = function (deviceName, limit) {
  try {
    var wasEnabled = isCommandLogOptionOn();
    var loggingEnabled = ensureCommandLogEnabled();
    var log = ipc.commandLog();
    var total = log.getEntryCount();
    var cap = limit && limit > 0 ? Math.min(limit, 500) : 50;
    var entries = [];

    for (var i = total - 1; i >= 0 && entries.length < cap; i--) {
      var entry = log.getEntryAt(i);
      if (!entry) continue;
      var dev = entry.getDeviceName();
      if (deviceName && dev !== deviceName) continue;
      entries.push({
        timestamp: entry.getTimeToString(),
        device: dev,
        prompt: entry.getPrompt(),
        command: entry.getCommand(),
        resolvedCommand: entry.getResolvedCommand(),
      });
    }

    return {
      success: true,
      result: {
        totalEntries: total,
        returned: entries.length,
        entries: entries,
        loggingEnabled: loggingEnabled,
        note: wasEnabled
          ? undefined
          : "Command logging was off and has now been turned on. Only commands entered from now on are recorded.",
      },
    };
  } catch (error) {
    return fail("Error getting command log", error);
  }
};

setPower = function (deviceName, power) {
  try {
    var device = ipc.network().getDevice(deviceName);
    if (!device) {
      return { success: false, error: "Device not found: " + deviceName };
    }
    device.setPower(power);
    return {
      success: true,
      message: deviceName + " powered " + (power ? "on" : "off"),
    };
  } catch (error) {
    return fail("Error setting device power", error);
  }
};

removeLink = function (links) {
  try {
    var linksToRemove = [];

    if (typeof links === "object" && links !== null && !Array.isArray(links)) {
      linksToRemove = [links];
    } else if (Array.isArray(links)) {
      linksToRemove = links;
    } else {
      return {
        success: false,
        error:
          "Invalid input: provide link object {device, port} or array of link objects",
      };
    }

    var workspace = ipc.appWindow().getActiveWorkspace().getLogicalWorkspace();
    var results = [];
    var successCount = 0;
    var failCount = 0;

    for (var i = 0; i < linksToRemove.length; i++) {
      var link = linksToRemove[i];
      var deviceName = link.device || link.deviceName;
      var portName = link.port || link.portName;

      if (!deviceName || !portName) {
        results.push({
          device: deviceName,
          port: portName,
          success: false,
          error: "Missing device or port",
        });
        failCount++;
        continue;
      }

      var device = ipc.network().getDevice(deviceName);
      if (!device) {
        results.push({
          device: deviceName,
          port: portName,
          success: false,
          error: "Device not found",
        });
        failCount++;
        continue;
      }

      var result = workspace.deleteLink(deviceName, portName);

      if (result === true) {
        results.push({
          device: deviceName,
          port: portName,
          success: true,
          message: "Link removed successfully",
        });
        successCount++;
      } else {
        results.push({
          device: deviceName,
          port: portName,
          success: false,
          error: "Failed to remove link",
        });
        failCount++;
      }
    }

    return {
      success: failCount === 0,
      totalLinks: linksToRemove.length,
      successCount: successCount,
      failCount: failCount,
      results: results,
    };
  } catch (error) {
    return fail("Error removing links", error);
  }
};

var WIRELESS_CARDS = { 8: "PT-HOST-NM-1W", 18: "PT-LAPTOP-NM-1W" };

function macKey(mac) {
  var key = String(mac || "").replace(/[^0-9a-f]/gi, "").toLowerCase();
  return /^0*$/.test(key) ? "" : key;
}

function joinedApMac(device) {
  try {
    return macKey(device.getProcess("WirelessClientProcess").getCurrentApMac());
  } catch (e) {
    return "";
  }
}

function fitWirelessCard(device, model) {
  var old = "";
  try {
    old = String(device.getRootModule().getModuleAt(0).getModuleNameAsString() || "");
  } catch (e) {}
  device.setPower(false);
  try {
    device.removeModule("0");
    device.addModule("0", allModuleTypes[model], model);
    if (wirelessPort(device)) return true;
    if (allModuleTypes[old] !== undefined) {
      device.addModule("0", allModuleTypes[old], old);
    }
    return false;
  } finally {
    device.setPower(true);
  }
}

startWireless = function (deviceName) {
  try {
    var device = ipc.network().getDevice(deviceName);
    if (!device) {
      return { success: false, error: "Device " + deviceName + " not found" };
    }

    if (wirelessPort(device)) {
      if (!joinedApMac(device)) {
        device.setPower(false);
        device.setPower(true);
      }
      return { success: true, cardInstalled: false };
    }

    var model = WIRELESS_CARDS[device.getType()];
    if (!model) {
      return {
        success: false,
        error: deviceName + " cannot use Wi-Fi. Use a laptop, PC, tablet or smartphone.",
      };
    }
    var wired = wiredHostPort(device);
    if (wired && wired.getLink()) {
      return {
        success: false,
        error: deviceName + " has a cable on " + wired.getName() +
          ". The Wi-Fi card replaces that port, so remove the cable with removeLink first.",
      };
    }
    if (!fitWirelessCard(device, model)) {
      return { success: false, error: "Packet Tracer refused the Wi-Fi card " + model + " in " + deviceName };
    }
    return { success: true, cardInstalled: true };
  } catch (error) {
    return fail("Error starting Wi-Fi", error);
  }
};

readWireless = function (deviceName) {
  try {
    var device = ipc.network().getDevice(deviceName);
    if (!device) {
      return { success: false, error: "Device " + deviceName + " not found" };
    }
    var port = wirelessPort(device);
    if (!port) {
      return { success: false, error: deviceName + " has no Wi-Fi port" };
    }

    var apMac = joinedApMac(device);
    var joined = null;
    var accessPoints = [];
    var count = ipc.network().getDeviceCount();
    for (var i = 0; i < count; i++) {
      var other = ipc.network().getDeviceAt(i);
      var radio = null;
      try { radio = other.getProcess("WirelessServerProcess"); } catch (e) {}
      if (!radio) continue;
      var ap = { name: other.getName(), ssid: null, open: null };
      try { ap.ssid = String(radio.getSsid()); } catch (e1) {}
      try { ap.open = Number(radio.getEncryptType()) === 0; } catch (e2) {}
      try {
        if (apMac && macKey(radio.getPort().getMacAddress()) === apMac) joined = ap.name;
      } catch (e3) {}
      accessPoints.push(ap);
    }

    return {
      success: true,
      associated: apMac !== "",
      accessPoint: joined,
      interface: port.getName(),
      ipaddress: String(port.getIpAddress()),
      subnetMask: String(port.getSubnetMask()),
      accessPoints: accessPoints,
    };
  } catch (error) {
    return fail("Error reading Wi-Fi", error);
  }
};

saveNetwork = function (path, overwrite) {
  try {
    var fm = ipc.systemFileManager();
    var folder = String(path).replace(/\/[^\/]*$/, "") || "/";
    if (!fm.directoryExists(folder)) {
      return { success: false, error: "Folder does not exist: " + folder };
    }
    var existed = fm.fileExists(path);
    if (existed && overwrite !== true) {
      return {
        success: false,
        error: "File already exists: " + path + ". Pass overwrite=true to replace it, or use another name.",
      };
    }
    var stamp = function () {
      return fm.getFileModificationTime(path) + "|" + fm.getFileCheckSum(path);
    };
    var before = existed ? stamp() : null;

    ipc.appWindow().fileSaveAsNoPrompt(path, false);

    var size = fm.fileExists(path) ? fm.getFileSize(path) : 0;
    if (!(size > 0) || (existed && stamp() === before)) {
      return {
        success: false,
        error: "Packet Tracer did not write " + path + ". Check that the folder and file are writable.",
      };
    }
    return { success: true, message: "Network saved to " + path, path: path, bytes: size };
  } catch (error) {
    return fail("Error saving network", error);
  }
};

function visibleDeviceCount() {
  var total = ipc.network().getDeviceCount();
  var visible = 0;
  for (var i = 0; i < total; i++) {
    if (!HIDDEN_DEVICE_TYPES[ipc.network().getDeviceAt(i).getType()]) visible++;
  }
  return visible;
}

openNetwork = function (path, discardCurrent) {
  try {
    if (!ipc.systemFileManager().fileExists(path)) {
      return { success: false, error: "File not found: " + path };
    }
    var current = visibleDeviceCount();
    if (current > 0 && discardCurrent !== true) {
      return {
        success: false,
        error: "The workspace has " + current + " device(s) that opening a file would discard. " +
          "Save them with saveNetwork first, then pass discardCurrent=true.",
      };
    }
    ipc.appWindow().fileNew(false);
    var code = Number(ipc.appWindow().fileOpen(path));
    if (code !== 0) {
      return {
        success: false,
        error: "Packet Tracer could not open " + path + " (code " + code + "). The workspace is now empty.",
      };
    }
    return {
      success: true,
      message: "Opened " + path,
      path: path,
      deviceCount: visibleDeviceCount(),
    };
  } catch (error) {
    return fail("Error opening network", error);
  }
};

// Batch helper: devices -> links -> pcConfigs in one MCP round-trip.
buildTopology = function (devices, links, pcConfigs, stopOnError) {
  try {
    var stop = stopOnError !== false;
    var deviceResults = [];
    var linkResults = [];
    var pcResults = [];
    var failed = false;

    var deviceList = Array.isArray(devices) ? devices : [];
    var linkList = Array.isArray(links) ? links : [];
    var pcList = Array.isArray(pcConfigs) ? pcConfigs : [];

    var i;
    var item;
    var r;

    for (i = 0; i < deviceList.length; i++) {
      item = deviceList[i] || {};
      r = addDevice(item.deviceName, item.deviceModel, item.x, item.y);
      deviceResults.push({
        deviceName: item.deviceName,
        success: !!(r && r.success),
        message: r && (r.message || r.error),
      });
      if (!(r && r.success)) {
        failed = true;
        if (stop) {
          return {
            success: false,
            stoppedEarly: true,
            stage: "devices",
            deviceResults: deviceResults,
            linkResults: linkResults,
            pcResults: pcResults,
            error: (r && r.error) || "addDevice failed",
          };
        }
      }
    }

    for (i = 0; i < linkList.length; i++) {
      item = linkList[i] || {};
      r = addLink(
        item.device1Name,
        item.device1Interface,
        item.device2Name,
        item.device2Interface,
        item.linkType
      );
      linkResults.push({
        device1Name: item.device1Name,
        device2Name: item.device2Name,
        success: !!(r && r.success),
        message: r && (r.message || r.error),
      });
      if (!(r && r.success)) {
        failed = true;
        if (stop) {
          return {
            success: false,
            stoppedEarly: true,
            stage: "links",
            deviceResults: deviceResults,
            linkResults: linkResults,
            pcResults: pcResults,
            error: (r && r.error) || "addLink failed",
          };
        }
      }
    }

    for (i = 0; i < pcList.length; i++) {
      item = pcList[i] || {};
      r = configurePcIp(
        item.deviceName,
        item.dhcpEnabled,
        item.ipaddress,
        item.subnetMask,
        item.defaultGateway,
        item.dnsServer
      );
      pcResults.push({
        deviceName: item.deviceName,
        success: !!(r && r.success),
        message: r && (r.message || r.error),
      });
      if (!(r && r.success)) {
        failed = true;
        if (stop) {
          return {
            success: false,
            stoppedEarly: true,
            stage: "pcConfigs",
            deviceResults: deviceResults,
            linkResults: linkResults,
            pcResults: pcResults,
            error: (r && r.error) || "configurePcIp failed",
          };
        }
      }
    }

    return {
      success: !failed,
      stoppedEarly: false,
      deviceCount: deviceList.length,
      linkCount: linkList.length,
      pcConfigCount: pcList.length,
      deviceResults: deviceResults,
      linkResults: linkResults,
      pcResults: pcResults,
    };
  } catch (error) {
    return fail("Error building topology", error);
  }
};
