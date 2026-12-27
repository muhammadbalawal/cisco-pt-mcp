"""Tool schemas exposed to MCP clients.

Tool names match the JS function names in ``extension/source/userfunctions.js``
exactly so ``bridge.py`` can forward by name without translation.
"""

from __future__ import annotations

# IOS interface naming pattern reused by addLink / removeLink. The second
# branch covers ports PT never enumerates but still resolves by name in
# createLink ("RS 232", USB, Coaxial...).
INTERFACE_PATTERN = (
    r"^((GigabitEthernet|FastEthernet|Ethernet|Management|Serial|Console|RS232|AUX|Vlan|Port|Gi|Fa|Se)"
    r"( ?\d+)?(/\d+){0,2}|RS ?232|RS-232|Aux|USB ?\d*|Coaxial ?\d*|Cellular ?\d*"
    r"|Modem ?\d*|Internet|Switch|PC)$"
)

# Cable types accepted by addLink / buildTopology. Keep aligned with
# allLinkTypes in extension/source/links.js (aliases excluded).
LINK_TYPES = [
    "straight",
    "cross",
    "roll",
    "fiber",
    "phone",
    "cable",
    "serial",
    "auto",
    "console",
    "wireless",
    "coaxial",
    "octal",
    "cellular",
    "usb",
    "custom_io",
]

# Device models accepted by addDevice / buildTopology. Each one must exist in
# allDeviceTypes in extension/source/devices.js.
DEVICE_MODELS = [
    "2911",
    "1841",
    "1941",
    "2811",
    "2901",
    "ISR4321",
    "ISR4331",
    "2960-24TT",
    "2950-24",
    "2950T-24",
    "3560-24PS",
    "3650-24PS",
    "Switch-PT",
    "Hub-PT",
    "AccessPoint-PT",
    "Linksys-WRT300N",
    "HomeRouter-PT-AC",
    "5505",
    "5506-X",
    "Cloud-PT",
    "DSL-Modem-PT",
    "Cable-Modem-PT",
    "PC-PT",
    "Laptop-PT",
    "Server-PT",
    "Printer-PT",
    "TabletPC-PT",
    "SMARTPHONE-PT",
    "7960",
    "SBC-PT",
    "MCU-PT",
    "Light",
    "Street Lamp",
    "Fan",
    "Door",
    "Garage Door",
    "Window",
    "Webcam",
    "Motion Detector",
    "Smoke Detector",
    "Fire Sprinkler",
    "Siren",
    "Thermostat",
    "Temperature Monitor",
    "Old Car",
    "LCD",
]

TOOLS: list[dict] = [
    {
        "name": "addDevice",
        "description": (
            "Add a single network device to the workspace. For multiple devices "
            "plus links/IPs, prefer buildTopology (one round-trip). Call "
            "getNetwork first if unsure whether the chosen deviceName is already "
            "taken; names must be unique."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "deviceName": {
                    "type": "string",
                    "description": "Unique name for the device (must not already exist).",
                },
                "deviceModel": {
                    "type": "string",
                    "enum": DEVICE_MODELS,
                    "description": (
                        "Device model. Router: 2911/1841/1941/2811/2901/"
                        "ISR4321/ISR4331. Switch: 2960-24TT/2950-24/2950T-24/"
                        "Switch-PT, layer 3: 3560-24PS/3650-24PS. Wi-Fi: "
                        "AccessPoint-PT, or the routers Linksys-WRT300N/"
                        "HomeRouter-PT-AC. Firewall (ASA): 5505/5506-X. WAN: "
                        "Cloud-PT/DSL-Modem-PT/Cable-Modem-PT. End device: "
                        "PC-PT/Laptop-PT/Server-PT/Printer-PT/TabletPC-PT/"
                        "SMARTPHONE-PT, IP phone: 7960. Port names differ per "
                        "model: read them with getDeviceInfo before addLink."
                    ),
                },
                "x": {"type": "number", "description": "X coordinate on workspace."},
                "y": {"type": "number", "description": "Y coordinate on workspace."},
            },
            "required": ["deviceName", "deviceModel", "x", "y"],
        },
    },
    {
        "name": "addModule",
        "description": (
            "Add an interface module to a device. Powers the device off, "
            "installs the module, powers it back on. The slot is a path "
            'string. For example, a WIC-2T in slot "0/0" of a 2811 adds '
            "Serial0/0/0 and Serial0/0/1. If you pass a bare "
            'integer N, the paths "N", "0/N" and "N/0" are tried '
            "automatically."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "deviceName": {
                    "type": "string",
                    "description": "Existing device name.",
                },
                "slot": {
                    "type": ["integer", "string"],
                    "description": (
                        'Slot path string (e.g. "0/0", "0/1"). An integer '
                        'or numeric string N auto-tries "N", "0/N", "N/0".'
                    ),
                },
                "model": {
                    "type": "string",
                    "description": "Module model, e.g. HWIC-2T (serial), NM-4E (ethernet).",
                },
            },
            "required": ["deviceName", "slot", "model"],
        },
    },
    {
        "name": "addLink",
        "description": (
            "Connect two devices with a cable. Both interfaces must be free "
            "(in_use=false in getNetwork output). If unsure, call getNetwork "
            "first."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "device1Name": {"type": "string"},
                "device1Interface": {
                    "type": "string",
                    "pattern": INTERFACE_PATTERN,
                    "description": "Free interface on device 1.",
                },
                "device2Name": {"type": "string"},
                "device2Interface": {
                    "type": "string",
                    "pattern": INTERFACE_PATTERN,
                    "description": "Free interface on device 2.",
                },
                "linkType": {
                    "type": "string",
                    "enum": LINK_TYPES,
                    "description": (
                        "Cable type. 'auto' resolves the type from the two "
                        "port types (recommended default). 'console' uses "
                        'the hidden ports "RS 232" (PC) and "Console" '
                        "(router). They are not listed by getDeviceInfo but "
                        "connect fine by name; misspellings are retried "
                        "automatically. 'serial' needs a serial module on "
                        "both devices: install one with addModule first "
                        '(e.g. WIC-2T or HWIC-2T in slot "0/0"), then use '
                        "the Serial0/x/y ports it adds. usb/custom_io/cellular/"
                        "octal are for IoT and end devices."
                    ),
                },
            },
            "required": [
                "device1Name",
                "device1Interface",
                "device2Name",
                "device2Interface",
                "linkType",
            ],
        },
    },
    {
        "name": "removeDevice",
        "description": "Remove one or more devices from the workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "deviceNames": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Array of existing device names to remove.",
                },
            },
            "required": ["deviceNames"],
        },
    },
    {
        "name": "removeLink",
        "description": "Remove one or more cables. Each entry identifies one endpoint of the link.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "links": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "device": {"type": "string"},
                            "port": {"type": "string", "pattern": INTERFACE_PATTERN},
                        },
                        "required": ["device", "port"],
                    },
                    "description": "Array of {device, port} endpoints.",
                },
            },
            "required": ["links"],
        },
    },
    {
        "name": "configurePcIp",
        "description": (
            "Configure IP settings on a PC or end device, on its cable port or, "
            "for a device on Wi-Fi, its wireless port. Call connectWireless "
            "before this for Wi-Fi."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "deviceName": {
                    "type": "string",
                    "description": "PC name (must exist).",
                },
                "dhcpEnabled": {
                    "type": "boolean",
                    "description": "True for DHCP, false for static IP.",
                },
                "ipaddress": {
                    "type": "string",
                    "description": "IP address (if static).",
                },
                "subnetMask": {
                    "type": "string",
                    "description": "Subnet mask (if static).",
                },
                "defaultGateway": {"type": "string", "description": "Default gateway."},
                "dnsServer": {"type": "string", "description": "DNS server."},
            },
            "required": ["deviceName"],
        },
    },
    {
        "name": "configureIosDevice",
        "description": (
            "Run IOS commands on a router, switch or firewall (ASA) and return "
            "the output of each one. Commands are typed into the device console starting "
            "from global config mode, so do not send 'enable' or 'configure "
            "terminal'. Exec commands (show, ping, traceroute, write, copy, "
            "clear, debug) work from here too: they are run with 'do' "
            "automatically. Use this both to configure and to verify, e.g. "
            '"show ip interface brief" or "show ip route". A command IOS '
            "refuses is reported with rejected=true and its error text, and "
            "success is false. The running config is saved afterwards unless "
            "save is false."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "deviceName": {"type": "string"},
                "commands": {
                    "type": "string",
                    "description": "Newline-separated IOS commands.",
                },
                "save": {
                    "type": "boolean",
                    "description": (
                        "Save the running config with 'write memory' when "
                        "done (default true). Pass false for read-only "
                        "checks such as show commands."
                    ),
                },
                "commandTimeoutMs": {
                    "type": "integer",
                    "minimum": 1000,
                    "maximum": 120000,
                    "description": (
                        "Longest wait for one slow command such as ping or "
                        "traceroute (default 30000)."
                    ),
                },
            },
            "required": ["deviceName", "commands"],
        },
    },
    {
        "name": "getNetwork",
        "description": (
            "Snapshot of the entire workspace: every device, its interfaces "
            "(with in_use flags), and every cable. Each interface also "
            "reports its link light (light: off, amber, green or blink; a "
            "cabled port that is down shows 'off', drawn as a red triangle "
            "on the canvas), portUp (status) and protocolUp (line "
            "protocol); each connection has up=true only when both ends "
            "have port and protocol up. Use these to check whether a link "
            "is down, e.g. after shutdown or a powered-off device. Hidden ports "
            '(Console, "RS 232", WIC serials) appear in interfaces once a '
            "cable uses them. Call this before addLink or removeDevice when "
            "unsure of current state."
        ),
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "getWorkspaceImage",
        "description": (
            "Screenshot of the Packet Tracer logical workspace, returned as "
            "an image: devices, their labels, cables and link-light "
            "triangles (green up, red down). Use it to look at "
            "the topology the way a student sees it. For exact per-port "
            "state prefer getNetwork."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "format": {
                    "type": "string",
                    "enum": ["PNG", "JPG"],
                    "description": "Image format (default PNG).",
                },
            },
            "required": [],
        },
    },
    {
        "name": "getDeviceInfo",
        "description": "Detailed info about one device, including interfaces and incident links.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "deviceName": {"type": "string"},
            },
            "required": ["deviceName"],
        },
    },
    {
        "name": "setSimulationMode",
        "description": (
            "Switch Packet Tracer between simulation mode and realtime mode. "
            "stepSimulation and getPduResults need simulation mode. sendPdu turns "
            "it on by itself."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "toSimMode": {
                    "type": "boolean",
                    "description": "true = simulation mode, false = realtime mode.",
                },
            },
            "required": ["toSimMode"],
        },
    },
    {
        "name": "getSimulationStatus",
        "description": (
            "Query the current simulation state: mode (realtime or simulation), "
            "elapsed simulation time, PDU frame count, and current frame index."
        ),
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "stepSimulation",
        "description": (
            "Step the simulation forward or backward, or reset it entirely. "
            "PT must already be in simulation mode (use setSimulationMode first)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "direction": {
                    "type": "string",
                    "enum": ["forward", "backward", "reset"],
                    "description": (
                        "'forward' advances one step, 'backward' goes back one step, "
                        "'reset' clears all PDUs and returns to time 0."
                    ),
                },
                "steps": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Number of steps to take (ignored for 'reset'). Defaults to 1.",
                },
            },
            "required": ["direction"],
        },
    },
    {
        "name": "sendPdu",
        "description": (
            "Add an ICMP ping PDU between two devices using PT's native Simple PDU mechanism. "
            "Automatically enables simulation mode if not already active. "
            "Use stepSimulation to advance and getPduResults to check if the ping succeeded."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "sourceDevice": {
                    "type": "string",
                    "description": "Name of the source device.",
                },
                "destinationDevice": {
                    "type": "string",
                    "description": "Name of the destination device.",
                },
            },
            "required": ["sourceDevice", "destinationDevice"],
        },
    },
    {
        "name": "renameDevice",
        "description": "Rename an existing device. The new name must be unique in the workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "deviceName": {"type": "string", "description": "Current device name."},
                "newName": {
                    "type": "string",
                    "description": "New unique name for the device.",
                },
            },
            "required": ["deviceName", "newName"],
        },
    },
    {
        "name": "moveDevice",
        "description": "Move a device to new coordinates on the logical workspace canvas.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "deviceName": {
                    "type": "string",
                    "description": "Device to reposition.",
                },
                "x": {"type": "number", "description": "New X coordinate."},
                "y": {"type": "number", "description": "New Y coordinate."},
            },
            "required": ["deviceName", "x", "y"],
        },
    },
    {
        "name": "setPower",
        "description": "Power a device on or off.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "deviceName": {"type": "string", "description": "Device name."},
                "power": {
                    "type": "boolean",
                    "description": "true = power on, false = power off.",
                },
            },
            "required": ["deviceName", "power"],
        },
    },
    {
        "name": "getPduResults",
        "description": (
            "Read the outcome of PDUs in the current simulation: "
            "source, destination, traffic type, and status (accepted/dropped/in_transit/etc). "
            "Call after stepSimulation to verify connectivity. "
            "Use the types filter to show only ICMP, TCP, etc. and hide STP/DTP background noise."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "types": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Only return frames matching these traffic type names "
                        '(e.g. ["ICMP"], ["ICMP","ARP"]). Omit to return all frames.'
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "getCommandLog",
        "description": (
            "Read the IOS command history logged by Packet Tracer. "
            "Optionally filter by device name and cap the number of returned entries."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "deviceName": {
                    "type": "string",
                    "description": "Return only entries from this device. Omit to return all devices.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 500,
                    "description": "Maximum entries to return, newest first. Defaults to 50.",
                },
            },
            "required": [],
        },
    },
    {
        "name": "runPcCommand",
        "description": (
            "Run a command in a PC/Laptop's Command Prompt (e.g. "
            '"ping 192.168.1.2", "ipconfig", "telnet 192.168.0.1") and '
            "return {success, output, prompt}. Long-running commands are "
            "polled until output settles and the C:\\> prompt returns, or "
            "timeoutMs expires. Requires the current PT extension."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "deviceName": {
                    "type": "string",
                    "description": "PC/Laptop/Server name (must exist).",
                },
                "command": {
                    "type": "string",
                    "description": "Command line to execute in the device Command Prompt.",
                },
                "timeoutMs": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 60000,
                    "description": "Max wait in ms (default 15000, capped at 60000).",
                },
            },
            "required": ["deviceName", "command"],
        },
    },
    {
        "name": "buildTopology",
        "description": (
            "Build a topology in ONE call: add devices, create links, and optionally "
            "configure PC IPs. Prefer this over many sequential addDevice/addLink/"
            "configurePcIp calls. It is much faster because it avoids repeated MCP "
            "round-trips. Order: devices first, then links, then pcConfigs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "devices": {
                    "type": "array",
                    "description": "Devices to add, in order.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "deviceName": {"type": "string"},
                            "deviceModel": {
                                "type": "string",
                                "enum": DEVICE_MODELS,
                            },
                            "x": {"type": "number"},
                            "y": {"type": "number"},
                        },
                        "required": ["deviceName", "deviceModel", "x", "y"],
                    },
                },
                "links": {
                    "type": "array",
                    "description": (
                        "Cables to create after devices exist. Same rules "
                        "as addLink: prefer 'auto'; console uses "
                        '"RS 232"<->"Console"; serial needs a serial '
                        "module installed with addModule first."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "device1Name": {"type": "string"},
                            "device1Interface": {
                                "type": "string",
                                "pattern": INTERFACE_PATTERN,
                            },
                            "device2Name": {"type": "string"},
                            "device2Interface": {
                                "type": "string",
                                "pattern": INTERFACE_PATTERN,
                            },
                            "linkType": {
                                "type": "string",
                                "enum": LINK_TYPES,
                            },
                        },
                        "required": [
                            "device1Name",
                            "device1Interface",
                            "device2Name",
                            "device2Interface",
                            "linkType",
                        ],
                    },
                },
                "pcConfigs": {
                    "type": "array",
                    "description": "Optional PC/end-device IP settings applied after links.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "deviceName": {"type": "string"},
                            "dhcpEnabled": {"type": "boolean"},
                            "ipaddress": {"type": "string"},
                            "subnetMask": {"type": "string"},
                            "defaultGateway": {"type": "string"},
                            "dnsServer": {"type": "string"},
                        },
                        "required": ["deviceName"],
                    },
                },
                "stopOnError": {
                    "type": "boolean",
                    "description": (
                        "If true (default), stop at the first failed step. "
                        "If false, continue and report all failures."
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "connectWireless",
        "description": (
            "Put a laptop, PC, tablet or smartphone on Wi-Fi. Fits a Wi-Fi card "
            "if the device has none (this replaces its cable port, so the "
            "device must not be cabled), then waits until it joins and returns "
            "the access point. The workspace needs an AccessPoint-PT or a Wi-Fi "
            "router first. Only open networks with the default name can be "
            "joined: Wi-Fi passwords have to be set by hand in Packet Tracer. "
            "Set the IP afterwards with configurePcIp."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "deviceName": {
                    "type": "string",
                    "description": "Laptop, PC, tablet or smartphone name (must exist).",
                },
            },
            "required": ["deviceName"],
        },
    },
    {
        "name": "saveNetwork",
        "description": (
            "Save the open network as a .pkt file. Refuses to replace an "
            "existing file unless overwrite is true; only pass that when the "
            "user agreed to replace it."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": (
                        "Full path, e.g. ~/Documents/lab3.pkt. The folder must "
                        "exist. .pkt is added when missing."
                    ),
                },
                "overwrite": {
                    "type": "boolean",
                    "description": "Replace the file if it exists (default false).",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "openNetwork",
        "description": (
            "Open a .pkt file in Packet Tracer. This closes the current network. "
            "Refuses when the workspace has devices unless discardCurrent is "
            "true; save with saveNetwork first, or ask the user."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Full path of the .pkt file, e.g. ~/Documents/lab3.pkt.",
                },
                "discardCurrent": {
                    "type": "boolean",
                    "description": (
                        "Close the current network without saving it (default false)."
                    ),
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "explainPing",
        "description": (
            "Ping from one device to another and explain the result hop by hop, "
            "using Packet Tracer's own reasons. When the ping fails, stoppedAt "
            "names the device that stopped it and why holds the reasons, e.g. "
            "an access list or a missing route. Use this first when something "
            "cannot be reached. Runs in simulation mode and switches back."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "sourceDevice": {
                    "type": "string",
                    "description": "Name of the device that sends the ping.",
                },
                "destinationDevice": {
                    "type": "string",
                    "description": "Name of the device to reach.",
                },
            },
            "required": ["sourceDevice", "destinationDevice"],
        },
    },
    {
        "name": "addNote",
        "description": (
            "Write a text note on the logical workspace. Returns its id for "
            "removeDrawings."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text of the note."},
                "x": {"type": "integer", "description": "X coordinate."},
                "y": {"type": "integer", "description": "Y coordinate."},
            },
            "required": ["text", "x", "y"],
        },
    },
    {
        "name": "drawZone",
        "description": (
            "Draw a labeled colored box around devices, e.g. one per VLAN, "
            "subnet or office. Place the devices first: the box does not follow "
            "them. Returns ids for removeDrawings."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "label": {
                    "type": "string",
                    "description": 'Name shown in the box, e.g. "Sales VLAN 10".',
                },
                "deviceNames": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Devices to put inside the box.",
                },
                "color": {
                    "type": "string",
                    "enum": ["blue", "green", "red", "orange", "purple", "gray"],
                    "description": "Color of the box (default blue).",
                },
            },
            "required": ["label", "deviceNames"],
        },
    },
    {
        "name": "removeDrawings",
        "description": "Remove notes and boxes by the ids addNote and drawZone returned.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Ids to remove.",
                },
            },
            "required": ["ids"],
        },
    },
    {
        "name": "runDeviceCode",
        "description": (
            "Run code inside a programmable device and return what it prints. "
            "SBC-PT runs Python. MCU-PT and smart devices (Light, Siren, Old Car...) "
            "run an old JavaScript without array methods such as map, where "
            "Serial.println prints. The code is added to the device's own program, "
            "so it can call that program's functions. Examples: 'setState(2)' "
            "turns a Light on; 'setState(1)' sets off a Siren; 'function loop() { "
            "if (getX() < 700) moveBy(6, 0); delay(50); }' drives an Old Car to "
            "x=700. Always stop moving devices at an edge, or Packet Tracer gets "
            "slow. Never wait or loop forever outside loop(). An error stops the "
            "program; the next call restarts it, without functions added before. "
            "RealHTTPServer and RealHTTPClient reach the user's real network: that "
            "needs setInternetAccess, and the user must click Yes on a popup. "
            "Anyone on the same network can open a page served this way."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "deviceName": {
                    "type": "string",
                    "description": "Name of the programmable device.",
                },
                "code": {
                    "type": "string",
                    "description": "Python for SBC-PT, JavaScript for the others.",
                },
            },
            "required": ["deviceName", "code"],
        },
    },
    {
        "name": "setInternetAccess",
        "description": (
            "Turn Packet Tracer's setting 'Enable External Network Access from "
            "Device Scripts' on or off. It lets programs inside simulated devices "
            "use the user's real network, so only turn it on when the user agreed. "
            "Turn it off again afterwards if wasEnabled was false."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean", "description": "true = on."},
            },
            "required": ["enabled"],
        },
    },
    {
        "name": "listWindows",
        "description": (
            "List the open Packet Tracer windows with their devices. When several "
            "are open, pass the window number to every other tool."
        ),
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
]

# Internal bridge functions — callable through PTBridge.call_tool by the
# Python side (e.g. runPcCommand's start/poll helpers) but never listed
# to MCP clients.
_INTERNAL_TOOLS: list[dict] = [
    {
        "name": "deviceProgram",
        "description": "Internal: one step of running code on a device.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tracePing",
        "description": "Internal: one step of an explained ping.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "startPcCommand",
        "description": "Internal: start a PC Command Prompt command.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "iosSession",
        "description": "Internal: one step of an IOS console session.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "readPcOutput",
        "description": "Internal: read PC Command Prompt output since baseline.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "startWireless",
        "description": "Internal: fit a Wi-Fi card and restart the radio.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "readWireless",
        "description": "Internal: read the Wi-Fi state of a device.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

TOOLS_BY_NAME: dict[str, dict] = {t["name"]: t for t in TOOLS + _INTERNAL_TOOLS}
