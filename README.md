<div align="center">

<img src="assets/logo.png" alt="AlexiRay Logo" width="128" height="128" />

# AlexiRay

**Chrome-only V2Ray / Xray & Sing-box client with a Fluffy Liquid Glass UI.**

✦ *Designed by Alex Project* ✦

[![Version](https://img.shields.io/badge/version-2.0.0-7c5cff?style=flat-square)](https://github.com/alexanderson05/v2ray-Extension/releases)
[![Cores](https://img.shields.io/badge/cores-Xray%20%7C%20Sing--box-00d4ff?style=flat-square)](https://github.com/alexanderson05/v2ray-Extension)
[![License](https://img.shields.io/badge/license-MIT-22c55e?style=flat-square)](LICENSE)

</div>

---

**AlexiRay** routes **only Chrome's traffic** through your proxy tunnel using Chrome's native `chrome.proxy` API — your Windows system proxy and other apps remain completely untouched.

## Features

- **Chrome-Only Tunneling**: Proxies only Google Chrome (and Chromium-based browsers) via local SOCKS5 without modifying system-wide proxy settings.
- **Dual-Core Engine (`Xray-core` & `Sing-box`)**:
  - Switch between **Xray-core** and **Sing-box** directly in Settings.
  - **Pre-bundled Xray-core** (`extension/core/`) included out of the box so it's ready right away, plus automatic GitHub updates (SHA-256 verified for Xray) for both cores.
  - Smart auto-selection: `hysteria2://` & `tuic://` automatically use Sing-box; `xhttp` automatically uses Xray.
- **Supported Protocols & Transports**:
  - `vless://`, `vmess://`, `trojan://`, `ss://`, `hysteria2://` (`hy2://`), `tuic://`
  - TCP, WebSocket (`ws`), gRPC, HTTP/2 (`h2`), HTTPUpgrade, XHTTP, TLS, uTLS, and REALITY
- **Subscriptions & Configs**:
  - Paste single config links or Base64/plain subscription URLs.
  - Shows data usage bar and expiry date when provided by the server, with scheduled auto-updates.
- **Fluffy Liquid Glass UI**:
  - Frosted translucent glassmorphism, soft ambient glow, pill controls, dark theme, and full **Persian (فارسی)** & **English** support.
- **Tools & Safety**:
  - Multi-threaded **TCP Ping** for all servers, sort by ping, and **Real Delay** test through the active tunnel.
  - Routing modes: **Global**, **Bypass Iran** (`.ir` + Iranian IPs direct), and custom always-direct domains.
  - Built-in **Watchdog** (never leaves Chrome stuck on a dead proxy) and **Log Drawer** with one-click copy.

## Installation (v2.0.0)

1. Download the `AlexiRay-v2.0.0.zip` from **[Releases](https://github.com/alexanderson05/v2ray-Extension/releases)** and extract it (or clone this repository).
2. Open `chrome://extensions`, enable **Developer mode**, click **Load unpacked**, and select the `extension` folder (the one containing `manifest.json`).
3. Click the **AlexiRay** icon in Chrome:
   - On first run, click **Download setup file** (`AlexiRay-Setup.bat`) and double-click it once to register the lightweight Native Messaging helper (`%LOCALAPPDATA%\AlexiRay`).
   - Return to the popup and click **Check again** — Xray-core is detected/updated automatically and you're ready to go.
4. Open the **Add** tab, paste your subscription link or configs, pick a server, and press the power button.

> **Note:** If you previously used v1.x or V2 Client, run the new `AlexiRay-Setup.bat` once so Chrome registers `com.alexiray.host`.

## Architecture

```text
Chrome Extension (AlexiRay UI)
   ├── chrome.proxy (SOCKS5 127.0.0.1:10808, Chrome traffic only)
   └── Native Messaging ──► host.py (Python 3.8+) ──► Xray-core / Sing-box
```

## License

MIT — © Alex Anderson (Alex Project)
