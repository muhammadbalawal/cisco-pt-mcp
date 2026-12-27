# cisco-pt-mcp

<!-- mcp-name: io.github.muhammadbalawal/cisco-pt-mcp -->

[![cisco-pt-mcp on Glama](https://glama.ai/mcp/servers/muhammadbalawal/cisco-pt-mcp/badges/score.svg)](https://glama.ai/mcp/servers/muhammadbalawal/cisco-pt-mcp)

Let AI clients control a running Cisco Packet Tracer instance. Open source.

![Demo](https://raw.githubusercontent.com/muhammadbalawal/cisco-pt-mcp/main/docs/demo.gif)

---

## Install

Two components. Five minutes.

### 1. MCP Server

[Install uv](https://docs.astral.sh/uv/getting-started/installation/) if you don't have it, then register with your client:

**Claude Code**
```sh
claude mcp add cisco-pt-mcp --scope user -- uvx cisco-pt-mcp
```

**Droid** (Factory)
```sh
droid mcp add cisco-pt-mcp "uvx cisco-pt-mcp"
```

**Cursor** (`~/.cursor/mcp.json` or `.cursor/mcp.json` per project)
```json
{
  "mcpServers": {
    "cisco-pt-mcp": { "command": "uvx", "args": ["cisco-pt-mcp"] }
  }
}
```

**VS Code** (`.vscode/mcp.json`)
```json
{
  "servers": {
    "cisco-pt-mcp": {
      "type": "stdio",
      "command": "uvx",
      "args": ["cisco-pt-mcp"]
    }
  }
}
```

**Codex CLI** (`~/.codex/config.toml`)
```toml
[mcp_servers.cisco-pt-mcp]
command = "uvx"
args = ["cisco-pt-mcp"]
```

### 2. Packet Tracer Extension

1. Open Packet Tracer.
2. Go to **Extensions → Scripting → Configure PT Script Modules…**
3. Click **Add** and select [`cisco-pt-mcp.pts`](extension/cisco-pt-mcp.pts).
4. Restart Packet Tracer.

### 3. Run

Click **Extensions → Packet Tracer MCP** to open the bridge window, then start your MCP client. The status pill flips to `connected` within a second. Start prompting.

### Not connecting?

The bridge port (7531) is opened by the Python server, not by Packet Tracer, and the server only runs while your MCP client is running.

1. Restart your MCP client after adding the server, then check that it lists `cisco-pt-mcp` as connected (`/mcp` in Claude Code).
2. Run `uvx cisco-pt-mcp@latest --help` in a terminal. If it prints an error, the server cannot start.
3. Open **Extensions → Packet Tracer MCP** and leave the window open. Its Activity list shows connection errors.
4. Use one MCP client at a time. Only one server can hold the port.

Tested with Packet Tracer 9.0.1. If it still does not connect, [open an issue](https://github.com/muhammadbalawal/cisco-pt-mcp/issues) with your Packet Tracer version and a screenshot of the window.

### Update

Update both parts. New tools need the new extension.

1. Run `uvx cisco-pt-mcp@latest --help` once. Without `@latest`, `uvx` can keep using the version it downloaded before.
2. Download the new [`cisco-pt-mcp.pts`](https://github.com/muhammadbalawal/cisco-pt-mcp/raw/main/extension/cisco-pt-mcp.pts).
3. In Packet Tracer, go to **Extensions → Scripting → Configure PT Script Modules…**, remove the old module and add the new file.
4. Restart Packet Tracer and your MCP client.

If you are on a version older than 0.2.1, please update. Older versions let any website open in your browser connect to the bridge.

### Configuration

The defaults work for most setups. These environment variables can be set in your MCP client's server config:

| Variable | Default | Meaning |
|---|---|---|
| `CISCO_PT_MCP_TOOL_TIMEOUT` | `60` | Seconds to wait for Packet Tracer to answer one tool call. Raise it for long IOS command bursts. |
| `CISCO_PT_MCP_BIND_WAIT` | `10` | Seconds to wait for an old instance to free the bridge port at startup. |
| `CISCO_PT_MCP_LOG_LEVEL` | `INFO` | Log level for stderr output. Same as `--log-level`. |
| `CISCO_PT_MCP_WATCHDOG_INTERVAL` | `0` | Seconds between checks that the parent process is still alive. The server exits when it is orphaned. `0` turns the check off. |
| `CISCO_PT_MCP_PORT` | `7531` | Bridge port. The extension always connects to 7531, so only change this for tests. |

---

## Tools

| Tool | Description |
|---|---|
| `addDevice` | Drop a device onto the canvas: routers, switches, access points, Wi-Fi routers, firewalls, modems, PCs, laptops, phones, smart home devices and more (46 models) |
| `addModule` | Install an interface module into a device slot |
| `addLink` | Connect two devices with a cable |
| `removeDevice` | Delete one or more devices |
| `removeLink` | Delete one or more cables |
| `renameDevice` | Rename an existing device |
| `moveDevice` | Reposition a device on the canvas |
| `setPower` | Power a device on or off |
| `configurePcIp` | Set IP, subnet, gateway, DNS, or enable DHCP on a PC, over cable or Wi-Fi |
| `connectWireless` | Put a laptop, PC, tablet or phone on open Wi-Fi, fitting the Wi-Fi card if needed (no passwords) |
| `configureIosDevice` | Run IOS CLI commands on a router, switch or firewall and return each command's output (config, `show`, `ping`, `traceroute`) |
| `getNetwork` | Snapshot of all devices, interfaces, and cables, including each interface's link light, port status, and line protocol |
| `getWorkspaceImage` | Screenshot of the logical workspace (PNG or JPG) so the agent can see the topology and link lights |
| `getDeviceInfo` | Detailed view of a single device |
| `setSimulationMode` | Switch between simulation and realtime mode |
| `getSimulationStatus` | Query simulation state and frame count |
| `stepSimulation` | Step the simulation forward, backward, or reset |
| `sendPdu` | Add an ICMP ping PDU between two devices |
| `getPduResults` | Read PDU outcomes after stepping the simulation |
| `getCommandLog` | Read the IOS command history logged by Packet Tracer |
| `runPcCommand` | Run a command in a PC's Command Prompt (`ping`, `ipconfig`, …) and return its output. Requires an extension build that includes `startPcCommand`/`readPcOutput` |
| `buildTopology` | Add devices, links, and PC IP configs in one call |
| `saveNetwork` | Save the network as a `.pkt` file, without replacing a file unless told to |
| `openNetwork` | Open a `.pkt` file, without discarding the current network unless told to |
| `explainPing` | Ping between two devices and explain, hop by hop, where and why it stopped |
| `drawZone` | Draw a labeled colored box around devices, e.g. one per VLAN |
| `addNote` | Write a text note on the canvas |
| `removeDrawings` | Remove notes and boxes |
| `runDeviceCode` | Run code inside an SBC, MCU or smart device: switch lights, drive cars, serve a real web page |
| `setInternetAccess` | Let programs in simulated devices use your real network, or stop them |
| `listWindows` | List the open Packet Tracer windows, so one AI can work in several |

---

## License

MIT
