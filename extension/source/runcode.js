// PT-side runCode — evaluates a JS string and returns a {success, result, code} envelope.
// Wrap in an IIFE so "return ..." from the webview is valid, and use eval so
// the Script Module sandbox can see userfunctions.js globals (PT 8.0's
// new Function cannot).

function runCode(scriptText) {
  try {
    var result = eval("(function(){\n" + scriptText + "\n})()");
    // Return a JSON string: PT's $se bridge mangles object returns —
    // props may be invisible to JSON.stringify / `in` / dot access.
    return JSON.stringify({ success: true, result: result, code: scriptText });
  } catch (error) {
    return JSON.stringify({
      success: false,
      error: "Execution error: " + (error.message || String(error)),
      errorType: error.name || "Error",
      lineNumber: error.lineNumber,
      stack: error.stack,
      code: scriptText,
    });
  }
}

// ---------------------------------------------------------------------------
// Developer mode: load userfunctions.js from a folder on disk instead of the
// copy packed into the .pts, so edits can be tried without repacking.
//
// It is off unless the file "cisco-pt-mcp-dev.json" exists in Packet Tracer's
// user folder, containing {"sourceDir": "/path/to/extension/source"}. The
// folder to read is never taken from the network.
// ---------------------------------------------------------------------------

var DEV_CONFIG_NAME = "cisco-pt-mcp-dev.json";

function devConfigPath() {
  var folder = String(ipc.appWindow().getUserFolder() || "");
  if (folder && folder.charAt(folder.length - 1) !== "/") folder += "/";
  return folder + DEV_CONFIG_NAME;
}

function devConfig() {
  var fm = ipc.systemFileManager();
  var path = devConfigPath();
  if (!fm.fileExists(path)) return null;
  var parsed = JSON.parse(String(fm.getFileContents(path)));
  if (!parsed || typeof parsed.sourceDir !== "string" || !parsed.sourceDir) return null;
  var dir = parsed.sourceDir;
  if (dir.charAt(dir.length - 1) !== "/") dir += "/";
  return { sourceDir: dir };
}

devReload = function () {
  try {
    var cfg = devConfig();
    if (!cfg) {
      return {
        success: false,
        error: "Developer mode is off. Create " + devConfigPath() +
          " with {\"sourceDir\": \"<path to extension/source>\"} to enable it.",
      };
    }
    var fm = ipc.systemFileManager();
    var file = cfg.sourceDir + "userfunctions.js";
    if (!fm.fileExists(file)) {
      return { success: false, error: "File not found: " + file };
    }
    var text = String(fm.getFileContents(file));
    if (!text) {
      return { success: false, error: "File is empty or unreadable: " + file };
    }
    eval(text);
    return {
      success: true,
      message: "Reloaded userfunctions.js from disk",
      file: file,
      characters: text.length,
      modified: fm.getFileModificationTime(file),
    };
  } catch (error) {
    return {
      success: false,
      error: "Reload failed: " + (error.message || String(error)),
      lineNumber: error.lineNumber,
    };
  }
};

// Call any extension function by name. Developer mode only, so functions
// added to userfunctions.js can be tried before interface.js knows them.
devCall = function (name, args) {
  try {
    if (!devConfig()) {
      return { success: false, error: "Developer mode is off." };
    }
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(String(name))) {
      return { success: false, error: "Invalid function name: " + name };
    }
    var fn = eval(String(name));
    if (typeof fn !== "function") {
      return { success: false, error: "Not a function: " + name };
    }
    return fn.apply(null, args || []);
  } catch (error) {
    return { success: false, error: "devCall failed: " + (error.message || String(error)) };
  }
};
