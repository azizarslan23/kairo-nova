const { app, BrowserWindow } = require("electron");
const path = require("path");
const { spawn } = require("child_process");

const APP_URL = process.env.KAIRO_APP_URL || "http://localhost:8765";
let backendProc = null;

function ensureBackend() {
  const rootDir = path.resolve(__dirname, "..", "..");
  backendProc = spawn("python", ["-m", "interfaces.api_server"], {
    cwd: rootDir,
    stdio: "ignore",
    windowsHide: true
  });
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 920,
    minHeight: 620,
    title: "K.A.I.R.O. — Kontrol Merkezi",
    backgroundColor: "#050911",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false
    }
  });

  const tryLoad = () => {
    win.loadURL(APP_URL).catch(() => {
      setTimeout(tryLoad, 800);
    });
  };
  tryLoad();
}

app.whenReady().then(() => {
  ensureBackend();
  setTimeout(createWindow, 1200);
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (backendProc && !backendProc.killed) {
    backendProc.kill();
  }
  if (process.platform !== "darwin") app.quit();
});
