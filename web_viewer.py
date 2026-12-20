"""Localhost-only 60 FPS DXGI live screen stream with WebSocket direct input & client-side Canvas grid."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from typing import Any

from aiohttp import web

from command_parser import execute_line
from fast_capture import CaptureManager
from grid_capture import overlay_grid_on_jpeg
from input_controller import InputController, get_displays
from llm_manager import DEFAULT_MODELS_DIR, LocalLLMManager
import reactive_engine

_INDEX_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Display Grid Live Feed v2</title>
<style>
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: #0b0f16;
    color: #e2e8f0;
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    display: flex;
    flex-direction: column;
    height: 100vh;
    overflow: hidden;
    user-select: none;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    padding: 7px 14px;
    background: #141c28;
    border-bottom: 1px solid #1f2a3c;
  }
  header h1 {
    margin: 0;
    font-size: 13px;
    font-weight: 700;
    color: #38bdf8;
    letter-spacing: 0.2px;
  }
  label {
    display: flex;
    align-items: center;
    gap: 4px;
    font-size: 12px;
    color: #94a3b8;
    cursor: pointer;
  }
  select, button {
    background: #0f172a;
    color: #f1f5f9;
    border: 1px solid #334155;
    border-radius: 5px;
    padding: 3px 7px;
    font-size: 12px;
  }
  button {
    font-weight: 600;
    cursor: pointer;
    padding: 4px 10px;
  }
  #ctrlBtn.on { background: #16a34a; border-color: #16a34a; color: #fff; }
  #ctrlBtn.off { background: #475569; border-color: #475569; color: #e2e8f0; }
  #llmToggleBtn { background: #1e293b; border-color: #475569; color: #e2e8f0; }
  #llmToggleBtn.loaded { background: #7c3aed; border-color: #8b5cf6; color: #fff; }
  #telemetry {
    font-family: Consolas, monospace;
    font-size: 11px;
    color: #34d399;
    background: #0c1f1a;
    border: 1px solid #134e3a;
    padding: 3px 8px;
    border-radius: 4px;
    margin-left: auto;
  }
  #coordReadout {
    font-family: Consolas, monospace;
    font-size: 12px;
    font-weight: 700;
    color: #38bdf8;
    min-width: 90px;
    text-align: right;
  }
  .workspace {
    flex: 1;
    display: flex;
    overflow: hidden;
    min-height: 0;
  }
  main {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
    padding: 6px;
    background: #070a10;
    position: relative;
    min-width: 0;
  }
  aside#llmDrawer {
    width: 360px;
    background: #101722;
    border-left: 1px solid #1f2a3c;
    display: flex;
    flex-direction: column;
    overflow-y: auto;
    padding: 12px;
    gap: 10px;
    user-select: text;
  }
  aside#llmDrawer.hidden { display: none; }
  .card {
    background: #151e2c;
    border: 1px solid #243044;
    border-radius: 8px;
    padding: 10px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .card-title {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.6px;
    color: #94a3b8;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .vram-bar {
    height: 8px;
    background: #0b111c;
    border-radius: 99px;
    overflow: hidden;
    border: 1px solid #243044;
  }
  .vram-fill {
    height: 100%;
    width: 0%;
    background: linear-gradient(90deg, #10b981, #38bdf8);
    transition: width 0.25s ease;
  }
  .gpu-meta {
    display: flex;
    justify-content: space-between;
    font-family: Consolas, monospace;
    font-size: 11px;
    color: #cbd5e1;
  }
  .row { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
  .row > button, .row > input { font-size: 11px; }
  .btn-sec { background: #1e293b; border-color: #334155; color: #e2e8f0; }
  .btn-sec:hover { background: #334155; }
  .btn-load { background: #2563eb; border-color: #3b82f6; color: #fff; }
  .btn-load:hover { background: #1d4ed8; }
  .btn-danger { background: #dc2626; border-color: #ef4444; color: #fff; }
  .btn-danger:hover { background: #b91c1c; }
  .btn-accent { background: #059669; border-color: #10b981; color: #fff; }
  .banner {
    font-size: 11px;
    padding: 7px 9px;
    border-radius: 6px;
    background: #271b0c;
    border: 1px solid #784b10;
    color: #fcd34d;
    line-height: 1.4;
  }
  .banner.ok {
    background: #0c221b;
    border-color: #14533c;
    color: #6ee7b7;
  }
  .banner code {
    background: rgba(0,0,0,0.35);
    padding: 1px 4px;
    border-radius: 3px;
    font-family: Consolas, monospace;
  }
  .model-item {
    background: #0f1622;
    border: 1px solid #263247;
    border-radius: 6px;
    padding: 8px;
    display: flex;
    flex-direction: column;
    gap: 5px;
  }
  .model-item.active { border-color: #8b5cf6; background: #17152e; }
  .model-name { font-size: 12px; font-weight: 600; color: #f1f5f9; word-break: break-all; }
  .badges { display: flex; gap: 4px; flex-wrap: wrap; }
  .badge {
    font-family: Consolas, monospace;
    font-size: 10px;
    padding: 1px 5px;
    border-radius: 4px;
    background: #1e293b;
    color: #cbd5e1;
  }
  .badge.vis { background: #4c1d95; color: #ddd6fe; }
  .badge.fit { background: #064e3b; color: #6ee7b7; }
  .badge.tight { background: #7f1d1d; color: #fca5a5; }
  .empty-models {
    font-size: 11px;
    color: #94a3b8;
    line-height: 1.5;
  }
  textarea#llmPrompt {
    width: 100%;
    min-height: 54px;
    background: #0b111c;
    color: #f1f5f9;
    border: 1px solid #334155;
    border-radius: 5px;
    padding: 6px;
    font-family: inherit;
    font-size: 12px;
    resize: vertical;
  }
  #llmOutput {
    font-family: Consolas, monospace;
    font-size: 11px;
    background: #090e17;
    border: 1px solid #1e293b;
    border-radius: 5px;
    padding: 7px;
    color: #cbd5e1;
    white-space: pre-wrap;
    max-height: 140px;
    overflow-y: auto;
    margin: 0;
  }
  #stage {
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
    max-width: 100%;
    max-height: 100%;
    width: 100%;
    height: 100%;
  }
  #feed {
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
    cursor: crosshair;
    border: 1px solid #1e293b;
    outline: none;
    display: block;
  }
  #feed:focus { border-color: #16a34a; }
  #gridCanvas {
    position: absolute;
    pointer-events: none;
    top: 0;
    left: 0;
  }
  footer {
    background: #141c28;
    border-top: 1px solid #1f2a3c;
    padding: 5px 14px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-family: Consolas, monospace;
    font-size: 11px;
    color: #cbd5e1;
  }
  .hint { color: #64748b; }
  .err { color: #f87171; }
</style>
</head>
<body>
<header>
  <h1>Display Grid Live v2</h1>
  <button id="ctrlBtn" class="on" type="button">Control: ON</button>
  <label><input id="hoverChk" type="checkbox"> Follow Hover</label>
  <label>Display
    <select id="dispSel">
      <option value="1" selected>D1</option>
    </select>
  </label>
  <label>Grid
    <select id="gridSel">
      <option value="0">Off</option>
      <option value="50">50px</option>
      <option value="100" selected>100px</option>
      <option value="200">200px</option>
    </select>
  </label>
  <label>FPS
    <select id="fpsSel">
      <option value="30">30</option>
      <option value="60" selected>60</option>
    </select>
  </label>
  <label>Quality
    <select id="qualSel">
      <option value="10">Fast</option>
      <option value="6" selected>Balanced</option>
      <option value="3">Sharp</option>
    </select>
  </label>
  <span id="telemetry">Connecting...</span>
  <span id="coordReadout">Hover X:Y</span>
  <button id="llmToggleBtn" type="button">Local LLM</button>
</header>
<div class="workspace">
  <main>
    <div id="stage">
      <img id="feed" tabindex="0" draggable="false" alt="Live desktop feed">
      <canvas id="gridCanvas"></canvas>
    </div>
  </main>
  <aside id="llmDrawer">
    <div class="card">
      <div class="card-title"><span>GPU Telemetry</span><span id="gpuTemp">--°C</span></div>
      <div id="gpuName" style="font-size:12px;font-weight:600;color:#f1f5f9;">Detecting GPU...</div>
      <div class="vram-bar"><div id="vramFill" class="vram-fill"></div></div>
      <div class="gpu-meta">
        <span id="vramText">-- / -- MiB</span>
        <span id="gpuUtil">Util --%</span>
      </div>
    </div>

    <div id="runtimeBanner" class="banner">Checking llama-server runtime...</div>

    <div class="card">
      <div class="card-title">
        <span>Models Folder (models/)</span>
        <span id="llmStateBadge" class="badge">idle</span>
      </div>
      <div class="row">
        <button id="openModelsBtn" class="btn-sec" type="button">Open Folder</button>
        <button id="rescanBtn" class="btn-sec" type="button">Rescan</button>
        <label style="margin-left:auto;">NGL <input id="nglInput" type="number" value="99" min="0" max="999" style="width:48px;background:#0b111c;color:#f1f5f9;border:1px solid #334155;border-radius:4px;padding:2px 4px;"></label>
        <label>Ctx <select id="ctxSel"><option value="2048">2K</option><option value="4096" selected>4K</option><option value="8192">8K</option></select></label>
      </div>
      <div id="modelsList" class="empty-models">Scanning models/...</div>
      <div id="loadedBar" class="row" style="display:none;justify-content:space-between;">
        <span id="loadedStats" style="font-family:Consolas,monospace;font-size:10px;color:#a78bfa;"></span>
        <button id="unloadBtn" class="btn-danger" type="button">Unload GPU</button>
      </div>
    </div>

    <div class="card">
      <div class="card-title"><span>Local Agent / Chat</span><span id="memBadge" class="badge">mem 0</span></div>
      <div class="row">
        <label><input id="screenChk" type="checkbox" checked> Screen</label>
        <label><input id="noThinkChk" type="checkbox" checked> No-Think (Fast)</label>
        <label><input id="useInstChk" type="checkbox"> Use Inst</label>
      </div>
      <textarea id="llmPrompt" placeholder="Ask local LLM or enter a desktop goal..."></textarea>
      <div class="row">
        <button id="askBtn" class="btn-load" type="button">Ask</button>
        <button id="stepBtn" class="btn-accent" type="button">1 Step</button>
        <button id="loopBtn" class="btn-sec" type="button">Start Loop</button>
        <button id="stopLoopBtn" class="btn-danger" type="button">Stop</button>
        <button id="clearMemBtn" class="btn-sec" type="button">Clear Mem</button>
      </div>
      <pre id="llmOutput">Drop a .gguf model in models/ and load it onto GPU to run everything locally.</pre>
    </div>

    <details id="instDetails" class="card">
      <summary class="card-title" style="cursor:pointer;">
        <span>Agent Instructions</span>
        <span style="font-size:10px;color:#64748b;text-transform:none;">agent_instructions.txt</span>
      </summary>
      <textarea id="instText" style="width:100%;min-height:150px;background:#0b111c;color:#e2e8f0;border:1px solid #334155;border-radius:5px;padding:6px;font-family:Consolas,monospace;font-size:11px;resize:vertical;"></textarea>
      <div class="row">
        <button id="saveInstBtn" class="btn-load" type="button">Save</button>
        <button id="resetInstBtn" class="btn-sec" type="button">Reset Default</button>
        <span id="instStatus" style="font-size:11px;color:#94a3b8;"></span>
      </div>
    </details>
  </aside>
</div>
<footer>
  <span id="statusText">Direct WebSocket input ready.</span>
  <span class="hint">Client-side Canvas grid (0ms server cost) · WS direct input · DXGI 60 FPS</span>
</footer>
<script>
  const feed = document.getElementById("feed");
  const canvas = document.getElementById("gridCanvas");
  const ctx = canvas.getContext("2d");
  const ctrlBtn = document.getElementById("ctrlBtn");
  const hoverChk = document.getElementById("hoverChk");
  const dispSel = document.getElementById("dispSel");
  const gridSel = document.getElementById("gridSel");
  const fpsSel = document.getElementById("fpsSel");
  const qualSel = document.getElementById("qualSel");
  const telemetry = document.getElementById("telemetry");
  const coordReadout = document.getElementById("coordReadout");
  const statusText = document.getElementById("statusText");

  const BUTTON_NAMES = ["left", "middle", "right"];
  const DISP_COLORS = ["#00e5ff", "#ffc400", "#ff40b4", "#69f0ae"];

  let controlOn = true;
  let displaysInfo = { virtual: { left: 0, top: 0, width: 1920, height: 1080 }, displays: [] };
  let isDragging = false;
  let lastMoveSent = 0;
  let ws = null;
  let lastWsRtt = null;
  let lastBackend = "DXGI";
  let lastStreamFps = 0;
  let lastFrameMs = 0;

  function setStatus(msg, isErr = false) {
    statusText.className = isErr ? "err" : "";
    statusText.textContent = msg;
  }

  function activeBounds() {
    const val = dispSel.value;
    if (val === "all") return displaysInfo.virtual;
    const idx = parseInt(val, 10);
    const d = displaysInfo.displays.find((x) => x.index === idx);
    return d || displaysInfo.virtual;
  }

  function updateTelemetry() {
    const wsTxt = (ws && ws.readyState === WebSocket.OPEN)
      ? (lastWsRtt !== null ? `WS ${lastWsRtt.toFixed(1)}ms` : "WS OK")
      : "WS ...";
    const fpsTxt = lastStreamFps > 0 ? `${lastStreamFps.toFixed(0)} FPS (${lastFrameMs.toFixed(0)}ms)` : "idle";
    telemetry.textContent = `${lastBackend} · ${fpsTxt} · ${wsTxt}`;
  }

  function drawGrid() {
    const rect = feed.getBoundingClientRect();
    const stageRect = document.getElementById("stage").getBoundingClientRect();
    const w = Math.round(rect.width);
    const h = Math.round(rect.height);
    if (w < 10 || h < 10) return;

    canvas.style.left = `${rect.left - stageRect.left}px`;
    canvas.style.top = `${rect.top - stageRect.top}px`;
    canvas.style.width = `${w}px`;
    canvas.style.height = `${h}px`;

    const dpr = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const step = parseInt(gridSel.value, 10) || 0;
    if (step <= 0) return;

    const bounds = activeBounds();
    const sx = w / bounds.width;
    const sy = h / bounds.height;
    const minor = Math.max(10, Math.floor(step / 2));

    const drawList = dispSel.value === "all"
      ? displaysInfo.displays
      : [bounds];

    drawList.forEach((d, idx) => {
      const color = DISP_COLORS[idx % DISP_COLORS.length];
      const ox = (d.left - bounds.left) * sx;
      const oy = (d.top - bounds.top) * sy;
      const dw = d.width * sx;
      const dh = d.height * sy;

      ctx.save();
      ctx.beginPath();
      ctx.rect(ox, oy, dw, dh);
      ctx.clip();

      // Minor grid
      ctx.strokeStyle = "rgba(255,255,255,0.12)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let lx = minor; lx < d.width; lx += minor) {
        if (lx % step === 0) continue;
        const px = Math.round(ox + lx * sx) + 0.5;
        ctx.moveTo(px, oy);
        ctx.lineTo(px, oy + dh);
      }
      for (let ly = minor; ly < d.height; ly += minor) {
        if (ly % step === 0) continue;
        const py = Math.round(oy + ly * sy) + 0.5;
        ctx.moveTo(ox, py);
        ctx.lineTo(ox + dw, py);
      }
      ctx.stroke();

      // Major grid
      ctx.strokeStyle = color + "70";
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let lx = 0; lx < d.width; lx += step) {
        const px = Math.round(ox + lx * sx) + 0.5;
        ctx.moveTo(px, oy);
        ctx.lineTo(px, oy + dh);
      }
      for (let ly = 0; ly < d.height; ly += step) {
        const py = Math.round(oy + ly * sy) + 0.5;
        ctx.moveTo(ox, py);
        ctx.lineTo(ox + dw, py);
      }
      ctx.stroke();

      // Border
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.strokeRect(ox + 1, oy + 1, dw - 2, dh - 2);

      // Axis labels
      ctx.font = "bold 10px Consolas, monospace";
      for (let lx = step; lx < d.width; lx += step) {
        const label = String(d.left + lx);
        const px = ox + lx * sx + 3;
        const tw = ctx.measureText(label).width;
        ctx.fillStyle = "rgba(10,14,22,0.78)";
        ctx.fillRect(px - 2, oy + 3, tw + 4, 13);
        ctx.fillStyle = "#f8fafc";
        ctx.fillText(label, px, oy + 13);
      }
      for (let ly = step; ly < d.height; ly += step) {
        const label = String(d.top + ly);
        const py = oy + ly * sy + 3;
        const tw = ctx.measureText(label).width;
        ctx.fillStyle = "rgba(10,14,22,0.78)";
        ctx.fillRect(ox + 4, py - 2, tw + 4, 13);
        ctx.fillStyle = "#f8fafc";
        ctx.fillText(label, ox + 6, py + 8);
      }

      ctx.restore();
    });
  }

  function updateStream() {
    const d = dispSel.value;
    const f = fpsSel.value;
    const q = qualSel.value;
    feed.src = `/stream.mjpg?display=${d}&fps=${f}&q=${q}&t=${Date.now()}`;
    drawGrid();
  }

  function connectWS() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.onopen = () => {
      setStatus("WebSocket connected — real-time direct input active.");
      updateTelemetry();
    };
    ws.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data);
        if (typeof data.t === "number") {
          lastWsRtt = performance.now() - data.t;
          updateTelemetry();
        }
        if (data.error) setStatus(`Input error: ${data.error}`, true);
      } catch (_) {}
    };
    ws.onclose = () => {
      updateTelemetry();
      setTimeout(connectWS, 1000);
    };
  }

  function sendInput(payload) {
    payload.t = performance.now();
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
      return;
    }
    fetch("/input", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      keepalive: true,
    }).catch((err) => setStatus(`Input error: ${err}`, true));
  }

  function eventToVirtual(e) {
    const rect = feed.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    const rx = (e.clientX - rect.left) / rect.width;
    const ry = (e.clientY - rect.top) / rect.height;
    if (rx < 0 || ry < 0 || rx > 1 || ry > 1) return null;
    const b = activeBounds();
    return {
      x: Math.round(b.left + rx * b.width),
      y: Math.round(b.top + ry * b.height),
    };
  }

  async function refreshInfo() {
    try {
      const res = await fetch("/info");
      const data = await res.json();
      displaysInfo = data.displays_info;
      if (data.capture_stats && data.capture_stats.length > 0) {
        const match = data.capture_stats.find((s) => String(s.key[0]) === dispSel.value) || data.capture_stats[0];
        lastBackend = match.backend || "DXGI";
        lastStreamFps = match.fps || 0;
        lastFrameMs = match.avg_ms || 0;
        updateTelemetry();
      }
      if (dispSel.options.length <= 1 && displaysInfo.displays.length > 0) {
        dispSel.innerHTML = "";
        displaysInfo.displays.forEach((d) => {
          const opt = document.createElement("option");
          opt.value = String(d.index);
          opt.textContent = `D${d.index} (${d.width}x${d.height})`;
          dispSel.appendChild(opt);
        });
        if (displaysInfo.displays.length > 1) {
          const optAll = document.createElement("option");
          optAll.value = "all";
          optAll.textContent = `All (${displaysInfo.virtual.width}x${displaysInfo.virtual.height})`;
          dispSel.appendChild(optAll);
        }
        dispSel.value = "__DEFAULT_DISPLAY__";
      }
      drawGrid();
    } catch (_) {}
  }

  ctrlBtn.addEventListener("click", () => {
    controlOn = !controlOn;
    ctrlBtn.className = controlOn ? "on" : "off";
    ctrlBtn.textContent = controlOn ? "Control: ON" : "Control: OFF";
    setStatus(controlOn ? "Direct control ON." : "Direct control paused.");
    if (controlOn) feed.focus();
  });

  feed.addEventListener("load", drawGrid);
  window.addEventListener("resize", drawGrid);
  feed.addEventListener("contextmenu", (e) => { if (controlOn) e.preventDefault(); });

  feed.addEventListener("mousedown", (e) => {
    if (!controlOn) return;
    e.preventDefault();
    feed.focus();
    const c = eventToVirtual(e);
    if (!c) return;
    isDragging = true;
    const btn = BUTTON_NAMES[e.button] || "left";
    sendInput({ type: "mousedown", button: btn, x: c.x, y: c.y });
    setStatus(`Mouse: ${btn} down @ ${c.x}:${c.y}`);
  });

  window.addEventListener("mouseup", (e) => {
    if (!controlOn || !isDragging) return;
    isDragging = false;
    const c = eventToVirtual(e);
    const btn = BUTTON_NAMES[e.button] || "left";
    if (c) {
      sendInput({ type: "mouseup", button: btn, x: c.x, y: c.y });
      setStatus(`Mouse: ${btn} up @ ${c.x}:${c.y}`);
    } else {
      sendInput({ type: "mouseup", button: btn });
      setStatus(`Mouse: ${btn} up`);
    }
  });

  feed.addEventListener("mousemove", (e) => {
    const c = eventToVirtual(e);
    if (!c) return;
    coordReadout.textContent = `${c.x}:${c.y}`;
    if (!controlOn || (!isDragging && !hoverChk.checked)) return;
    const now = performance.now();
    if (now - lastMoveSent < 16) return;
    lastMoveSent = now;
    sendInput({ type: "move", x: c.x, y: c.y });
  });

  feed.addEventListener("wheel", (e) => {
    if (!controlOn) return;
    e.preventDefault();
    const c = eventToVirtual(e);
    if (!c) return;
    const delta = e.deltaY < 0 ? 3 : -3;
    sendInput({ type: "wheel", delta, x: c.x, y: c.y });
    setStatus(`Wheel: ${delta > 0 ? "up" : "down"} @ ${c.x}:${c.y}`);
  }, { passive: false });

  const isTypingInUI = (target) => {
    const tag = (target && target.tagName) ? target.tagName.toUpperCase() : "";
    return tag === "SELECT" || tag === "INPUT" || tag === "BUTTON" || tag === "TEXTAREA";
  };

  window.addEventListener("keydown", (e) => {
    if (!controlOn || isTypingInUI(e.target)) return;
    e.preventDefault();
    if (e.repeat) return;
    sendInput({ type: "keydown", key: e.key, ctrl: e.ctrlKey, alt: e.altKey, shift: e.shiftKey });
    setStatus(`Key: ${e.key} (down)`);
  });

  window.addEventListener("keyup", (e) => {
    if (!controlOn || isTypingInUI(e.target)) return;
    e.preventDefault();
    sendInput({ type: "keyup", key: e.key, ctrl: e.ctrlKey, alt: e.altKey, shift: e.shiftKey });
    setStatus(`Key: ${e.key} (up)`);
  });

  // --- Local GPU LLM Dashboard ---
  const llmToggleBtn = document.getElementById("llmToggleBtn");
  const llmDrawer = document.getElementById("llmDrawer");
  const gpuName = document.getElementById("gpuName");
  const gpuTemp = document.getElementById("gpuTemp");
  const vramFill = document.getElementById("vramFill");
  const vramText = document.getElementById("vramText");
  const gpuUtil = document.getElementById("gpuUtil");
  const runtimeBanner = document.getElementById("runtimeBanner");
  const llmStateBadge = document.getElementById("llmStateBadge");
  const modelsList = document.getElementById("modelsList");
  const loadedBar = document.getElementById("loadedBar");
  const loadedStats = document.getElementById("loadedStats");
  const openModelsBtn = document.getElementById("openModelsBtn");
  const rescanBtn = document.getElementById("rescanBtn");
  const unloadBtn = document.getElementById("unloadBtn");
  const nglInput = document.getElementById("nglInput");
  const ctxSel = document.getElementById("ctxSel");
  const screenChk = document.getElementById("screenChk");
  const noThinkChk = document.getElementById("noThinkChk");
  const useInstChk = document.getElementById("useInstChk");
  const memBadge = document.getElementById("memBadge");
  const llmPrompt = document.getElementById("llmPrompt");
  const askBtn = document.getElementById("askBtn");
  const stepBtn = document.getElementById("stepBtn");
  const loopBtn = document.getElementById("loopBtn");
  const stopLoopBtn = document.getElementById("stopLoopBtn");
  const clearMemBtn = document.getElementById("clearMemBtn");
  const instText = document.getElementById("instText");
  const saveInstBtn = document.getElementById("saveInstBtn");
  const resetInstBtn = document.getElementById("resetInstBtn");
  const instStatus = document.getElementById("instStatus");
  const llmOutput = document.getElementById("llmOutput");

  llmToggleBtn.addEventListener("click", () => {
    llmDrawer.classList.toggle("hidden");
    setTimeout(drawGrid, 20);
  });

  function renderLLMStatus(st) {
    // GPU
    const g = st.gpu || {};
    if (g.available) {
      gpuName.textContent = g.name;
      gpuTemp.textContent = `${g.temp_c}°C`;
      const pct = g.total_mb > 0 ? Math.min(100, Math.round((g.used_mb / g.total_mb) * 100)) : 0;
      vramFill.style.width = `${pct}%`;
      vramText.textContent = `${g.used_mb} / ${g.total_mb} MiB (free ${g.free_mb})`;
      gpuUtil.textContent = `Util ${g.util_pct}%`;
    } else {
      gpuName.textContent = "NVIDIA GPU not detected";
      vramText.textContent = g.error || "--";
    }

    // Runtime
    if (st.runtime_installed) {
      runtimeBanner.className = "banner ok";
      runtimeBanner.innerHTML = `Runtime ready: <code>llama-server</code>`;
    } else {
      runtimeBanner.className = "banner";
      runtimeBanner.innerHTML = `Install GPU runtime: <code>winget install ggml.llamacpp</code> or drop <code>llama-server.exe</code> into <code>runtime/</code>.`;
    }

    // State badge
    llmStateBadge.textContent = st.agent_running ? "agent" : st.state;
    llmToggleBtn.className = st.state === "ready" ? "loaded" : "";
    if (typeof st.memory_count === "number") {
      memBadge.textContent = `mem ${st.memory_count}`;
      clearMemBtn.textContent = `Clear Mem (${st.memory_count})`;
    }

    if (st.loaded_model && (st.state === "loading" || st.state === "ready" || st.state === "error")) {
      loadedBar.style.display = "flex";
      const lat = st.last_latency_ms ? ` · ${st.last_latency_ms}ms` : "";
      const tps = st.last_tps ? ` · ${st.last_tps} tok/s` : "";
      loadedStats.textContent = `${st.state}: ${st.loaded_model.name}${lat}${tps}`;
    } else {
      loadedBar.style.display = "none";
    }

    if (st.last_error) {
      llmOutput.textContent = `ERROR: ${st.last_error}`;
    }

    // Models list
    const models = st.models || [];
    if (models.length === 0) {
      modelsList.innerHTML = `
        <div class="empty-models">
          No <code>.gguf</code> files found yet.<br>
          Click <b>Open Folder</b> and drop models inside <code>models/</code>.<br><br>
          <b>Best for 8 GB VRAM (RTX 3050):</b><br>
          • Qwen2.5-VL-3B-Instruct Q4_K_M + mmproj<br>
          • Gemma-3-4B-IT Q4_K_M + mmproj<br>
          • Qwen3-4B Q4_K_M (fast text)
        </div>`;
    } else {
      modelsList.innerHTML = "";
      models.forEach((m) => {
        const isActive = st.loaded_model && st.loaded_model.rel_path === m.rel_path && st.state !== "idle";
        const div = document.createElement("div");
        div.className = `model-item${isActive ? " active" : ""}`;
        const fitBadge = m.fits_vram === true
          ? `<span class="badge fit">~${m.est_vram_mb} MiB · Fits</span>`
          : (m.fits_vram === false ? `<span class="badge tight">~${m.est_vram_mb} MiB · Tight</span>` : "");
        const visBadge = m.has_vision ? `<span class="badge vis">VISION</span>` : "";
        div.innerHTML = `
          <div class="model-name">${m.name}</div>
          <div class="badges">
            <span class="badge">${m.size_gb} GB</span>
            <span class="badge">${m.quant}</span>
            ${visBadge}
            ${fitBadge}
          </div>
          <div class="row">
            <button type="button" class="${isActive ? "btn-sec" : "btn-load"}" data-rel="${m.rel_path}">
              ${isActive ? (st.state === "loading" ? "Loading..." : "Loaded") : "Load to GPU"}
            </button>
          </div>`;
        div.querySelector("button").addEventListener("click", () => loadModel(m.rel_path));
        modelsList.appendChild(div);
      });
    }

    if (st.agent_logs && st.agent_logs.length > 0 && !st.last_error) {
      const latest = st.agent_logs.slice(-5).map((e) =>
        e.error
          ? `[${e.ts}] ERR: ${e.error}`
          : `[${e.ts}] ${e.cmd || "DONE"} (${e.llm_ms}ms LLM, ${e.capture_ms}ms cap)`
      ).join("\n");
      if (st.agent_running) llmOutput.textContent = latest;
    }
  }

  async function refreshLLM() {
    try {
      const res = await fetch("/llm/status");
      renderLLMStatus(await res.json());
    } catch (_) {}
  }

  async function loadModel(relPath) {
    llmOutput.textContent = `Loading ${relPath} onto GPU...`;
    try {
      const res = await fetch("/llm/load", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          model: relPath,
          gpu_layers: parseInt(nglInput.value, 10) || 99,
          ctx_size: parseInt(ctxSel.value, 10) || 4096,
        }),
      });
      const data = await res.json();
      if (!res.ok) llmOutput.textContent = `ERROR: ${data.error || "Failed to load"}`;
      else renderLLMStatus(data);
    } catch (err) {
      llmOutput.textContent = `ERROR: ${err}`;
    }
  }

  openModelsBtn.addEventListener("click", () => fetch("/llm/open-folder", { method: "POST" }));
  rescanBtn.addEventListener("click", async () => {
    const res = await fetch("/llm/rescan", { method: "POST" });
    renderLLMStatus(await res.json());
  });
  unloadBtn.addEventListener("click", async () => {
    const res = await fetch("/llm/unload", { method: "POST" });
    renderLLMStatus(await res.json());
    llmOutput.textContent = "Model unloaded from GPU.";
  });
  async function loadInstructions() {
    try {
      const res = await fetch("/llm/instructions");
      const data = await res.json();
      if (res.ok && typeof data.text === "string") {
        instText.value = data.text;
      }
    } catch (_) {}
  }

  saveInstBtn.addEventListener("click", async () => {
    instStatus.textContent = "Saving...";
    try {
      const res = await fetch("/llm/instructions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: instText.value }),
      });
      const data = await res.json();
      if (!res.ok) instStatus.textContent = `ERR: ${data.error || "save failed"}`;
      else {
        instText.value = data.text;
        instStatus.textContent = "Saved";
      }
    } catch (err) {
      instStatus.textContent = `ERR: ${err}`;
    }
  });

  resetInstBtn.addEventListener("click", async () => {
    instStatus.textContent = "Resetting...";
    try {
      const res = await fetch("/llm/instructions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reset: true }),
      });
      const data = await res.json();
      if (!res.ok) instStatus.textContent = `ERR: ${data.error || "reset failed"}`;
      else {
        instText.value = data.text;
        instStatus.textContent = "Reset to default";
      }
    } catch (err) {
      instStatus.textContent = `ERR: ${err}`;
    }
  });

  clearMemBtn.addEventListener("click", async () => {
    try {
      const res = await fetch("/llm/memory/clear", { method: "POST" });
      if (res.ok) {
        memBadge.textContent = "mem 0";
        clearMemBtn.textContent = "Clear Mem (0)";
        setStatus("Cleared local agent step memory.");
      }
    } catch (_) {}
  });

  askBtn.addEventListener("click", async () => {
    const prompt = llmPrompt.value.trim();
    if (!prompt) return;
    llmOutput.textContent = "Thinking locally...";
    try {
      const res = await fetch("/llm/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt,
          include_screen: screenChk.checked,
          display: dispSel.value,
          no_think: noThinkChk.checked,
          use_instructions: useInstChk.checked,
          grid_step: parseInt(gridSel.value, 10) || 100,
        }),
      });
      const data = await res.json();
      if (!res.ok) llmOutput.textContent = `ERROR: ${data.error}`;
      else {
        const thoughtNote = data.thought && data.reply !== data.thought
          ? `\n\n[thought] ${data.thought.slice(0, 260)}${data.thought.length > 260 ? "..." : ""}`
          : "";
        llmOutput.textContent = `${data.reply}${thoughtNote}\n\n[${data.latency_ms}ms · ${data.tokens_per_sec || "?"} tok/s${data.used_vision ? " · vision" : ""}${data.no_think ? " · fast" : ""}]`;
      }
      refreshLLM();
    } catch (err) { llmOutput.textContent = `ERROR: ${err}`; }
  });
  stepBtn.addEventListener("click", async () => {
    const goal = llmPrompt.value.trim();
    if (!goal) return;
    llmOutput.textContent = "Running 1 local agent step...";
    try {
      const res = await fetch("/llm/agent/step", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          goal,
          display: dispSel.value,
          no_think: noThinkChk.checked,
          grid_step: parseInt(gridSel.value, 10) || 100,
        }),
      });
      const data = await res.json();
      if (!res.ok) llmOutput.textContent = `ERROR: ${data.error}`;
      else {
        const winLine = data.active_window ? `\nWin: ${data.active_window}` : "";
        const thoughtLine = data.thought ? `\n[thought] ${data.thought.slice(0, 200)}${data.thought.length > 200 ? "..." : ""}` : "";
        const logsLine = (data.logs && data.logs.length) ? `\n${data.logs.join("\n")}` : "";
        llmOutput.textContent = `CMD: ${data.cmd || "(empty)"}${winLine}\n[cap ${data.capture_ms}ms · LLM ${data.llm_ms}ms · exec ${data.exec_ms}ms · mem ${data.memory_count || 0}]${thoughtLine}${logsLine}`;
      }
      refreshLLM();
    } catch (err) { llmOutput.textContent = `ERROR: ${err}`; }
  });
  loopBtn.addEventListener("click", async () => {
    const goal = llmPrompt.value.trim();
    if (!goal) return;
    const res = await fetch("/llm/agent/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        goal,
        display: dispSel.value,
        max_steps: 30,
        no_think: noThinkChk.checked,
        grid_step: parseInt(gridSel.value, 10) || 100,
      }),
    });
    const data = await res.json();
    if (!res.ok) llmOutput.textContent = `ERROR: ${data.error}`;
    else renderLLMStatus(data);
  });
  stopLoopBtn.addEventListener("click", async () => {
    const res = await fetch("/llm/agent/stop", { method: "POST" });
    renderLLMStatus(await res.json());
  });

  dispSel.addEventListener("change", updateStream);
  gridSel.addEventListener("change", drawGrid);
  fpsSel.addEventListener("change", updateStream);
  qualSel.addEventListener("change", updateStream);

  gridSel.value = "__DEFAULT_GRID__";
  fpsSel.value = "__DEFAULT_FPS__";
  refreshInfo().then(() => {
    updateStream();
    connectWS();
    refreshLLM();
    loadInstructions();
    feed.focus();
  });
  setInterval(refreshInfo, 2000);
  setInterval(refreshLLM, 2500);
</script>
</body>
</html>
"""


def _execute_input_payload(controller: InputController, payload: dict[str, Any]) -> dict[str, Any]:
    ev_type = str(payload.get("type", "")).lower()
    t0 = time.perf_counter()

    if ev_type == "ping":
        return {"ok": True, "exec_ms": 0.0, "t": payload.get("t")}
    if ev_type == "info":
        return {
            "ok": True,
            "cursor": list(controller.get_cursor_pos()),
            "exec_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "t": payload.get("t"),
        }
    if ev_type == "move":
        controller.move(int(payload["x"]), int(payload["y"]))
    elif ev_type == "mousedown":
        btn = str(payload.get("button", "left"))
        x = int(payload["x"]) if payload.get("x") is not None else None
        y = int(payload["y"]) if payload.get("y") is not None else None
        controller.mouse_down(btn, x, y)
    elif ev_type == "mouseup":
        btn = str(payload.get("button", "left"))
        x = int(payload["x"]) if payload.get("x") is not None else None
        y = int(payload["y"]) if payload.get("y") is not None else None
        controller.mouse_up(btn, x, y)
    elif ev_type == "wheel":
        if payload.get("x") is not None and payload.get("y") is not None:
            controller.move(int(payload["x"]), int(payload["y"]))
        controller.scroll(int(payload.get("delta", 0)))
    elif ev_type in ("keydown", "keyup", "keytap"):
        action = "tap" if ev_type == "keytap" else ev_type[3:]
        controller.send_web_key(
            str(payload.get("key", "")),
            action=action,
            ctrl=bool(payload.get("ctrl", False)),
            alt=bool(payload.get("alt", False)),
            shift=bool(payload.get("shift", False)),
        )
    elif ev_type == "exec":
        cmd = str(payload.get("cmd", "")).strip()
        res = execute_line(cmd, controller, get_displays())
        return {
            "ok": not res.had_error,
            "logs": res.logs,
            "had_error": res.had_error,
            "exec_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "t": payload.get("t"),
        }
    else:
        return {"ok": False, "error": f"Unknown input type: {ev_type!r}", "t": payload.get("t")}

    return {
        "ok": True,
        "exec_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "t": payload.get("t"),
    }


def _parse_int(val: str | None, default: int, lo: int, hi: int) -> int:
    try:
        parsed = int(val) if val is not None else default
    except ValueError:
        parsed = default
    return max(lo, min(hi, parsed))


def create_app(
    default_grid: int = 100,
    default_display: str = "1",
    default_fps: int = 60,
    default_qv: int = 6,
) -> web.Application:
    app = web.Application()
    controller = InputController()
    capture_mgr = CaptureManager(idle_timeout_s=10.0)
    llm_mgr = LocalLLMManager(models_dir=DEFAULT_MODELS_DIR)
    app["controller"] = controller
    app["capture_mgr"] = capture_mgr
    app["llm_mgr"] = llm_mgr

    index_html = (
        _INDEX_HTML.replace("__DEFAULT_GRID__", str(default_grid))
        .replace("__DEFAULT_DISPLAY__", str(default_display))
        .replace("__DEFAULT_FPS__", str(default_fps))
    )

    async def handle_index(_req: web.Request) -> web.Response:
        return web.Response(text=index_html, content_type="text/html", headers={"Cache-Control": "no-store"})

    async def handle_info(_req: web.Request) -> web.Response:
        return web.json_response(
            {
                "displays_info": get_displays(),
                "cursor": list(controller.get_cursor_pos()),
                "capture_stats": capture_mgr.all_stats(),
            },
            headers={"Cache-Control": "no-store"},
        )

    async def handle_frame(req: web.Request) -> web.Response:
        display = req.query.get("display", default_display)
        qv = _parse_int(req.query.get("q"), default_qv, 2, 20)
        loop = asyncio.get_running_loop()
        jpeg, stats = await loop.run_in_executor(None, capture_mgr.get_frame_once, display, qv)
        return web.Response(
            body=jpeg,
            content_type="image/jpeg",
            headers={
                "Cache-Control": "no-store",
                "X-Capture-Backend": str(stats.get("backend", "unknown")),
                "X-Capture-Avg-Ms": str(stats.get("avg_ms", 0)),
            },
        )

    async def handle_stream(req: web.Request) -> web.StreamResponse:
        display = req.query.get("display", default_display)
        fps = _parse_int(req.query.get("fps"), default_fps, 5, 60)
        qv = _parse_int(req.query.get("q"), default_qv, 2, 20)

        resp = web.StreamResponse(
            status=200,
            reason="OK",
            headers={
                "Content-Type": "multipart/x-mixed-replace; boundary=frame",
                "Cache-Control": "no-store, no-cache, must-revalidate",
                "Pragma": "no-cache",
            },
        )
        await resp.prepare(req)

        key, hub = capture_mgr.acquire(display=display, fps=fps, qv=qv)
        loop = asyncio.get_running_loop()
        last_seq = 0
        try:
            while True:
                last_seq, frame = await loop.run_in_executor(None, hub.wait_for_frame, last_seq, 1.0)
                if frame is None:
                    break
                part = (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii")
                    + frame
                    + b"\r\n"
                )
                await resp.write(part)
        except (asyncio.CancelledError, ConnectionResetError, BrokenPipeError, OSError):
            pass
        finally:
            capture_mgr.release(key)
        return resp

    async def handle_ws(req: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20.0)
        await ws.prepare(req)
        try:
            async for msg in ws:
                if msg.type == web.WSMsgType.TEXT:
                    try:
                        payload = json.loads(msg.data)
                        reply = _execute_input_payload(controller, payload)
                    except Exception as exc:
                        reply = {"ok": False, "error": str(exc)}
                    await ws.send_json(reply)
                elif msg.type == web.WSMsgType.ERROR:
                    break
        except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
            pass
        return ws

    async def handle_input(req: web.Request) -> web.Response:
        try:
            payload = await req.json()
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        reply = _execute_input_payload(controller, payload)
        status = 200 if reply.get("ok") else 400
        return web.json_response(reply, status=status)

    async def handle_exec(req: web.Request) -> web.Response:
        try:
            payload = await req.json()
            cmd = str(payload.get("cmd", "")).strip()
        except Exception as exc:
            return web.json_response({"logs": [f"ERROR parsing request: {exc}"], "had_error": True}, status=400)
        t0 = time.perf_counter()
        result = execute_line(cmd, controller, get_displays())
        exec_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return web.json_response(
            {
                "logs": result.logs,
                "had_error": result.had_error,
                "exec_ms": exec_ms,
            }
        )

    async def handle_llm_status(_req: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        st = await loop.run_in_executor(None, llm_mgr.status)
        return web.json_response(st, headers={"Cache-Control": "no-store"})

    async def handle_llm_rescan(_req: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        st = await loop.run_in_executor(None, llm_mgr.status, True)
        return web.json_response(st, headers={"Cache-Control": "no-store"})

    async def handle_llm_open_folder(_req: web.Request) -> web.Response:
        llm_mgr.models_dir.mkdir(parents=True, exist_ok=True)
        try:
            if hasattr(os, "startfile"):
                os.startfile(str(llm_mgr.models_dir))
            return web.json_response({"ok": True, "path": str(llm_mgr.models_dir)})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def handle_llm_load(req: web.Request) -> web.Response:
        try:
            payload = await req.json()
            rel_path = str(payload.get("model", "")).strip()
            gpu_layers = int(payload.get("gpu_layers", 99))
            ctx_size = int(payload.get("ctx_size", 4096))
            loop = asyncio.get_running_loop()
            st = await loop.run_in_executor(None, llm_mgr.load_model, rel_path, gpu_layers, ctx_size)
            return web.json_response(st)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_llm_unload(_req: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        st = await loop.run_in_executor(None, llm_mgr.unload_model)
        return web.json_response(st)

    async def handle_llm_instructions_get(_req: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        text = await loop.run_in_executor(None, llm_mgr.get_instructions)
        return web.json_response(
            {"text": text, "path": str(llm_mgr.instructions_path)},
            headers={"Cache-Control": "no-store"},
        )

    async def handle_llm_instructions_post(req: web.Request) -> web.Response:
        try:
            payload = await req.json()
            loop = asyncio.get_running_loop()
            if bool(payload.get("reset", False)):
                text = await loop.run_in_executor(None, llm_mgr.reset_instructions)
            else:
                text = await loop.run_in_executor(None, llm_mgr.set_instructions, str(payload.get("text", "")))
            return web.json_response({"ok": True, "text": text})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_llm_memory_clear(_req: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, llm_mgr.clear_memory)
        return web.json_response(res)

    async def handle_llm_chat(req: web.Request) -> web.Response:
        try:
            payload = await req.json()
            prompt = str(payload.get("prompt", "")).strip()
            include_screen = bool(payload.get("include_screen", False))
            display = str(payload.get("display", default_display))
            no_think = bool(payload.get("no_think", True))
            use_instructions = bool(payload.get("use_instructions", False))
            grid_step = _parse_int(str(payload.get("grid_step", default_grid)), default_grid, 0, 1000)
            loop = asyncio.get_running_loop()
            jpeg = None
            has_vision = bool(llm_mgr._loaded_model and llm_mgr._loaded_model.get("has_vision"))
            if include_screen and has_vision:
                raw_jpeg, _ = await loop.run_in_executor(None, capture_mgr.get_frame_once, display, 8)
                if grid_step > 0:
                    info = get_displays()
                    cursor = controller.get_cursor_pos()
                    jpeg = await loop.run_in_executor(
                        None,
                        lambda: overlay_grid_on_jpeg(raw_jpeg, info, display=display, grid_step=grid_step, cursor_pos=cursor),
                    )
                else:
                    jpeg = raw_jpeg
            sys_prompt = await loop.run_in_executor(None, llm_mgr.get_instructions) if use_instructions else None
            res = await loop.run_in_executor(
                None,
                lambda: llm_mgr.chat(prompt, jpeg, system_prompt=sys_prompt, no_think=no_think),
            )
            return web.json_response(res)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_llm_agent_step(req: web.Request) -> web.Response:
        try:
            payload = await req.json()
            goal = str(payload.get("goal", "")).strip()
            display = str(payload.get("display", default_display))
            no_think = bool(payload.get("no_think", True))
            grid_step = _parse_int(str(payload.get("grid_step", default_grid)), default_grid, 0, 1000)
            loop = asyncio.get_running_loop()
            res = await loop.run_in_executor(
                None,
                lambda: llm_mgr.run_agent_step(goal, display, capture_mgr, controller, no_think=no_think, grid_step=grid_step),
            )
            return web.json_response(res)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_llm_agent_start(req: web.Request) -> web.Response:
        try:
            payload = await req.json()
            goal = str(payload.get("goal", "")).strip()
            display = str(payload.get("display", default_display))
            max_steps = int(payload.get("max_steps", 30))
            no_think = bool(payload.get("no_think", True))
            grid_step = _parse_int(str(payload.get("grid_step", default_grid)), default_grid, 0, 1000)
            loop = asyncio.get_running_loop()
            st = await loop.run_in_executor(
                None,
                lambda: llm_mgr.start_agent_loop(goal, display, capture_mgr, controller, max_steps=max_steps, no_think=no_think, grid_step=grid_step),
            )
            return web.json_response(st)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_llm_agent_stop(_req: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        st = await loop.run_in_executor(None, llm_mgr.stop_agent_loop)
        return web.json_response(st)

    async def on_cleanup(_app: web.Application) -> None:
        reactive_engine.stop_all()
        llm_mgr.shutdown()
        capture_mgr.shutdown()

    app.router.add_get("/", handle_index)
    app.router.add_get("/info", handle_info)
    app.router.add_get("/frame.jpg", handle_frame)
    app.router.add_get("/stream.mjpg", handle_stream)
    app.router.add_get("/ws", handle_ws)
    app.router.add_post("/input", handle_input)
    app.router.add_post("/exec", handle_exec)
    app.router.add_get("/llm/status", handle_llm_status)
    app.router.add_post("/llm/rescan", handle_llm_rescan)
    app.router.add_post("/llm/open-folder", handle_llm_open_folder)
    app.router.add_post("/llm/load", handle_llm_load)
    app.router.add_post("/llm/unload", handle_llm_unload)
    app.router.add_get("/llm/instructions", handle_llm_instructions_get)
    app.router.add_post("/llm/instructions", handle_llm_instructions_post)
    app.router.add_post("/llm/memory/clear", handle_llm_memory_clear)
    app.router.add_post("/llm/chat", handle_llm_chat)
    app.router.add_post("/llm/agent/step", handle_llm_agent_step)
    app.router.add_post("/llm/agent/start", handle_llm_agent_start)
    app.router.add_post("/llm/agent/stop", handle_llm_agent_stop)
    app.on_cleanup.append(on_cleanup)
    return app


def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    default_grid: int = 100,
    default_display: str = "1",
    default_fps: int = 60,
) -> None:
    app = create_app(
        default_grid=default_grid,
        default_display=default_display,
        default_fps=default_fps,
    )
    print(f"Display Grid Live v2 running at http://{host}:{port}")
    print("DXGI 60 FPS capture · WebSocket direct input · Client-side Canvas grid (0ms server cost)")
    print("Safety: Bound to localhost only. Ctrl+C to stop.")
    web.run_app(app, host=host, port=int(port), print=None)


def main() -> int:
    parser = argparse.ArgumentParser(description="Localhost DXGI 60 FPS live viewer for Display Grid")
    parser.add_argument("--port", type=int, default=8765, help="Local port (default: 8765)")
    parser.add_argument("--grid", type=int, default=100, help="Default grid spacing in pixels (0=Off)")
    parser.add_argument("--display", default="1", help="Default display: 1, 2, or all (default: 1)")
    parser.add_argument("--fps", type=int, default=60, help="Default stream FPS (default: 60)")
    args = parser.parse_args()
    serve(
        host="127.0.0.1",
        port=args.port,
        default_grid=args.grid,
        default_display=args.display,
        default_fps=args.fps,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
