const { contextBridge } = require("electron");

contextBridge.exposeInMainWorld("kairoDesktop", {
  isElectron: true,
  platform: process.platform
});
