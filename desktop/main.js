const { app, BrowserWindow, Menu, globalShortcut, ipcMain, screen } = require("electron");
const path = require("path");

const YUI_URL = process.env.YUI_UI_URL || "http://127.0.0.1:8321";
const MAX_LOAD_RETRIES = 10;
let mainWindow = null;
let summonWindow = null;
let backendWasUp = false;
let healthFailureSince = null;
let healthTimer = null;
let loadRetryTimer = null;
let fallbackShowTimer = null;
let loadRetries = 0;

function showMainWindowSafely() {
  if (mainWindow && !mainWindow.isDestroyed() && !mainWindow.isVisible()) {
    mainWindow.show();
  }
}

function clampOverlayBounds(workArea, winWidth, winHeight) {
  const minX = workArea.x;
  const minY = workArea.y;
  const maxX = Math.max(minX, workArea.x + workArea.width - winWidth);
  const maxY = Math.max(minY, workArea.y + workArea.height - winHeight);
  const rawX = workArea.x + workArea.width - winWidth - 16;
  const rawY = workArea.y + workArea.height - winHeight - 16;
  return {
    x: Math.min(maxX, Math.max(minX, rawX)),
    y: Math.min(maxY, Math.max(minY, rawY)),
  };
}

function loadOverlayUrl() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.loadURL(YUI_URL).catch((err) => {
    console.error("[Electron] loadURL error:", err?.message || err);
    scheduleLoadRetry();
  });
}

function scheduleLoadRetry() {
  if (loadRetryTimer || !mainWindow || mainWindow.isDestroyed()) return;
  if (loadRetries >= MAX_LOAD_RETRIES) {
    const localDist = path.join(__dirname, "..", "ui", "dist", "index.html");
    console.warn("[Electron] Max load retries reached; falling back to local dist:", localDist);
    mainWindow.loadFile(localDist).catch((err) => {
      console.error("[Electron] loadFile fallback failed:", err?.message || err);
    });
    return;
  }
  loadRetries += 1;
  loadRetryTimer = setTimeout(() => {
    loadRetryTimer = null;
    loadOverlayUrl();
  }, 1000);
}

function getOverlayBounds(isExpanded) {
  const { workArea } = screen.getPrimaryDisplay();
  const winWidth = isExpanded ? Math.min(460, workArea.width) : Math.min(260, workArea.width);
  const winHeight = isExpanded ? Math.min(760, workArea.height) : Math.min(136, workArea.height);
  const { x, y } = clampOverlayBounds(workArea, winWidth, winHeight);
  return { x, y, width: winWidth, height: winHeight };
}

function setOverlayExpandedBounds(isExpanded) {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const bounds = getOverlayBounds(Boolean(isExpanded));
  mainWindow.setBounds(bounds);
  mainWindow.setBackgroundColor("#00000000");
  mainWindow.setMenuBarVisibility(false);
}

function createOverlayWindow() {
  Menu.setApplicationMenu(null);

  const { x, y, width: winWidth, height: winHeight } = getOverlayBounds(false);

  mainWindow = new BrowserWindow({
    width: winWidth,
    height: winHeight,
    x,
    y,
    useContentSize: true,
    title: "",
    show: false,
    transparent: true,
    frame: false,
    thickFrame: false,
    hasShadow: false,
    resizable: false,
    maximizable: false,
    minimizable: false,
    fullscreenable: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    autoHideMenuBar: true,
    roundedCorners: false,
    backgroundColor: "#00000000",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.setBackgroundColor("#00000000");
  mainWindow.setMenuBarVisibility(false);
  mainWindow.setAlwaysOnTop(true, "screen-saver");
  mainWindow.setIgnoreMouseEvents(true, { forward: true });

  mainWindow.on("page-title-updated", (event) => {
    event.preventDefault();
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.setTitle("");
    }
  });

  mainWindow.once("ready-to-show", () => {
    showMainWindowSafely();
  });

  mainWindow.webContents.on("did-finish-load", () => {
    backendWasUp = true;
    loadRetries = 0;
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.setMenuBarVisibility(false);
      mainWindow.setTitle("");
      mainWindow.setBackgroundColor("#00000000");
    }
    if (fallbackShowTimer) {
      clearTimeout(fallbackShowTimer);
    }
    fallbackShowTimer = setTimeout(() => {
      fallbackShowTimer = null;
      showMainWindowSafely();
    }, 3000);
  });

  mainWindow.webContents.on("did-fail-load", (_event, errorCode, errorDesc) => {
    console.warn(`[Electron] did-fail-load (${errorCode}): ${errorDesc}; retry ${loadRetries + 1}/${MAX_LOAD_RETRIES}`);
    scheduleLoadRetry();
  });

  loadOverlayUrl();

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

function createSummonWindow() {
  if (summonWindow && !summonWindow.isDestroyed()) return summonWindow;

  summonWindow = new BrowserWindow({
    width: 390,
    height: 320,
    useContentSize: true,
    title: "",
    show: false,
    transparent: true,
    frame: false,
    thickFrame: false,
    hasShadow: false,
    resizable: false,
    maximizable: false,
    minimizable: false,
    fullscreenable: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    autoHideMenuBar: true,
    roundedCorners: false,
    backgroundColor: "#00000000",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  summonWindow.setBackgroundColor("#00000000");
  summonWindow.setMenuBarVisibility(false);
  summonWindow.setAlwaysOnTop(true, "screen-saver");
  summonWindow.setOpacity(0);
  summonWindow.on("page-title-updated", (event) => {
    event.preventDefault();
    if (summonWindow && !summonWindow.isDestroyed()) {
      summonWindow.setTitle("");
    }
  });
  const summonUrl = `${YUI_URL.replace(/\/+$/, "")}/summon`;
  summonWindow.loadURL(summonUrl).catch(() => {});

  summonWindow.on("blur", () => {
    if (summonWindow && !summonWindow.isDestroyed()) {
      summonWindow.setOpacity(0);
      summonWindow.hide();
    }
  });

  summonWindow.on("closed", () => {
    summonWindow = null;
  });

  return summonWindow;
}

async function triggerHighlightAndSummon() {
  const baseUrl = YUI_URL.replace(/\/+$/, "");
  let captured = { text: "", source_hwnd: 0, source_title: "" };
  try {
    // Capture BEFORE focusing summonWindow so source window keeps focus during Ctrl+C
    const resp = await fetch(`${baseUrl}/api/summon/capture`, {
      method: "POST",
      signal: AbortSignal.timeout(2500),
    });
    if (resp.ok) {
      const data = await resp.json();
      captured = {
        text: String(data.text || ""),
        source_hwnd: Number(data.source_hwnd || 0),
        source_title: String(data.source_title || ""),
      };
    }
  } catch (err) {
    console.warn("[Electron] summon capture failed:", err?.message || err);
  }

  const win = createSummonWindow();
  const cursor = screen.getCursorScreenPoint();
  const display = screen.getDisplayNearestPoint(cursor);
  const wa = display.workArea;
  const winW = 390;
  const winH = 320;
  const maxX = Math.max(wa.x, wa.x + wa.width - winW);
  const maxY = Math.max(wa.y, wa.y + wa.height - winH);
  const x = Math.min(maxX, Math.max(wa.x, cursor.x + 12));
  const y = Math.min(maxY, Math.max(wa.y, cursor.y + 12));

  win.setPosition(x, y);
  win.webContents.send("summon:open", captured);
  win.setOpacity(1);
  win.show();
  win.focus();
}

ipcMain.on("overlay:ignore-mouse", (_event, ignore) => {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (ignore) {
    mainWindow.setIgnoreMouseEvents(true, { forward: true });
  } else {
    mainWindow.setIgnoreMouseEvents(false);
  }
});

ipcMain.on("overlay:set-expanded", (_event, isExpanded) => {
  setOverlayExpandedBounds(Boolean(isExpanded));
});

ipcMain.on("overlay:ghost-hidden", (_event, hidden) => {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (hidden) {
    mainWindow.setIgnoreMouseEvents(true, { forward: true });
  } else {
    mainWindow.setIgnoreMouseEvents(false);
  }
});

ipcMain.on("overlay:quit", () => {
  app.quit();
});

ipcMain.on("summon:hide", () => {
  if (summonWindow && !summonWindow.isDestroyed()) {
    summonWindow.setOpacity(0);
    summonWindow.hide();
  }
});

ipcMain.handle("summon:replace", async (_event, payload) => {
  if (summonWindow && !summonWindow.isDestroyed()) {
    summonWindow.setOpacity(0);
    summonWindow.hide();
  }
  const baseUrl = YUI_URL.replace(/\/+$/, "");
  const resp = await fetch(`${baseUrl}/api/summon/replace`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload || {}),
    signal: AbortSignal.timeout(3000),
  });
  return resp.ok ? await resp.json() : { status: "error" };
});

function startBackendHealthWatchdog() {
  if (healthTimer) return;
  const healthUrl = `${YUI_URL.replace(/\/+$/, "")}/health`;
  healthTimer = setInterval(async () => {
    try {
      const resp = await fetch(healthUrl, { signal: AbortSignal.timeout(1500) });
      if (resp.ok) {
        backendWasUp = true;
        healthFailureSince = null;
        return;
      }
    } catch {
      // Backend unreachable
    }
    // Never quit before initial backend connection succeeds
    if (!backendWasUp) {
      return;
    }
    const now = Date.now();
    if (healthFailureSince === null) {
      healthFailureSince = now;
    } else if (now - healthFailureSince > 8000) {
      clearInterval(healthTimer);
      healthTimer = null;
      app.quit();
    }
  }, 3000);
}

app.whenReady().then(() => {
  createOverlayWindow();
  createSummonWindow();
  startBackendHealthWatchdog();

  try {
    globalShortcut.register("CommandOrControl+Shift+Y", () => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.send("overlay:toggle-expand");
      }
    });
    globalShortcut.register("CommandOrControl+Shift+L", () => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.send("overlay:toggle-live");
      }
    });
    globalShortcut.register("CommandOrControl+Shift+Space", () => {
      triggerHighlightAndSummon();
    });
  } catch {
    // Ignore if hotkey is already claimed
  }
});

app.on("will-quit", () => {
  if (healthTimer) {
    clearInterval(healthTimer);
    healthTimer = null;
  }
  if (loadRetryTimer) {
    clearTimeout(loadRetryTimer);
    loadRetryTimer = null;
  }
  if (fallbackShowTimer) {
    clearTimeout(fallbackShowTimer);
    fallbackShowTimer = null;
  }
  globalShortcut.unregisterAll();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
