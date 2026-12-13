const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("yuiOverlay", {
  isElectron: true,
  setIgnoreMouseEvents: (ignore) => {
    ipcRenderer.send("overlay:ignore-mouse", Boolean(ignore));
  },
  setExpandedBounds: (expanded) => {
    ipcRenderer.send("overlay:set-expanded", Boolean(expanded));
  },
  setGhostOverlayHidden: (hidden) => {
    ipcRenderer.send("overlay:ghost-hidden", Boolean(hidden));
  },
  onToggleExpand: (callback) => {
    const listener = () => callback();
    ipcRenderer.on("overlay:toggle-expand", listener);
    return () => ipcRenderer.removeListener("overlay:toggle-expand", listener);
  },
  onToggleLive: (callback) => {
    const listener = () => callback();
    ipcRenderer.on("overlay:toggle-live", listener);
    return () => ipcRenderer.removeListener("overlay:toggle-live", listener);
  },
  onSummonOpen: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("summon:open", listener);
    return () => ipcRenderer.removeListener("summon:open", listener);
  },
  hideSummonWindow: () => {
    ipcRenderer.send("summon:hide");
  },
  replaceInSourceWindow: (payload) => ipcRenderer.invoke("summon:replace", payload),
});
