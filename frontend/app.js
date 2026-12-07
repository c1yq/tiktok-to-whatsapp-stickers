const state = {
  stickers: new Map(),
  packs: [],
  filter: "all",
  browserRunning: false,
  autoscrolling: false,
  converting: false,
  waRunning: false,
  waAuthenticated: false,
  waSyncing: false,
};

let renderTimer = null;
function scheduleRender() {
  if (renderTimer) return;
  renderTimer = setTimeout(() => {
    renderTimer = null;
    render();
  }, 120);
}

const els = {
  browserPill: document.getElementById("browserPill"),
  browserPillText: document.getElementById("browserPillText"),
  waPill: document.getElementById("waPill"),
  waPillText: document.getElementById("waPillText"),
  btnLaunch: document.getElementById("btnLaunch"),
  btnAutoChat: document.getElementById("btnAutoChat"),
  btnAutoAll: document.getElementById("btnAutoAll"),
  btnStopScroll: document.getElementById("btnStopScroll"),
  btnClose: document.getElementById("btnClose"),
  btnWaLaunch: document.getElementById("btnWaLaunch"),
  btnWaClose: document.getElementById("btnWaClose"),
  btnWaSync: document.getElementById("btnWaSync"),
  btnWaStop: document.getElementById("btnWaStop"),
  btnUpload: document.getElementById("btnUpload"),
  fileInput: document.getElementById("fileInput"),
  dropOverlay: document.getElementById("dropOverlay"),
  scrollBanner: document.getElementById("scrollBanner"),
  scrollBannerText: document.getElementById("scrollBannerText"),
  packsPanel: document.getElementById("packsPanel"),
  packsList: document.getElementById("packsList"),
  filterTabs: document.getElementById("filterTabs"),
  countAll: document.getElementById("countAll"),
  countAnim: document.getElementById("countAnim"),
  countStatic: document.getElementById("countStatic"),
  btnConvert: document.getElementById("btnConvert"),
  btnClear: document.getElementById("btnClear"),
  progressWrap: document.getElementById("progressWrap"),
  progressText: document.getElementById("progressText"),
  progressPct: document.getElementById("progressPct"),
  progressFill: document.getElementById("progressFill"),
  emptyState: document.getElementById("emptyState"),
  stickerGrid: document.getElementById("stickerGrid"),
  outputPath: document.getElementById("outputPath"),
  btnOpenFolder: document.getElementById("btnOpenFolder"),
  btnDownloadZip: document.getElementById("btnDownloadZip"),
  btnHowTo: document.getElementById("btnHowTo"),
  howToModal: document.getElementById("howToModal"),
  btnCloseModal: document.getElementById("btnCloseModal"),
  toastContainer: document.getElementById("toastContainer"),
};

function toast(msg, kind = "ok") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  els.toastContainer.appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

function fmtBytes(bytes) {
  if (bytes == null) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / 1024).toFixed(0)} KB`;
}

function setBrowserState(running) {
  state.browserRunning = running;
  els.browserPill.classList.toggle("active", running);
  els.browserPillText.textContent = running ? "TikTok Connected" : "TikTok";
  els.btnClose.classList.toggle("hidden", !running);
  if (!running) setAutoScrollState(false, "");
  syncButtons();
}

function setWaState(wa) {
  if (!wa) return;
  state.waRunning = !!wa.browser_running;
  state.waAuthenticated = !!wa.authenticated;
  state.waSyncing = !!wa.syncing;

  els.waPill.classList.toggle("active", state.waRunning && state.waAuthenticated);
  els.waPill.classList.toggle("warn", state.waRunning && !state.waAuthenticated);
  if (!state.waRunning) {
    els.waPillText.textContent = "WhatsApp";
  } else if (!state.waAuthenticated) {
    els.waPillText.textContent = "WhatsApp · Scan QR";
  } else if (state.waSyncing) {
    els.waPillText.textContent = "WhatsApp · Syncing";
  } else {
    els.waPillText.textContent = "WhatsApp Ready";
  }

  els.btnWaClose.classList.toggle("hidden", !state.waRunning);
  els.btnWaStop.classList.toggle("hidden", !state.waSyncing);
  els.btnWaSync.classList.toggle("hidden", state.waSyncing);
  syncButtons();
}

function setAutoScrollState(running, message = "") {
  state.autoscrolling = running;
  els.btnStopScroll.classList.toggle("hidden", !running);
  els.scrollBanner.classList.toggle("hidden", !running);
  if (message) els.scrollBannerText.textContent = message;
  syncButtons();
}

function syncButtons() {
  const canScroll = state.browserRunning && !state.autoscrolling;
  els.btnAutoChat.disabled = !canScroll;
  els.btnAutoAll.disabled = !canScroll;

  const hasStickers = state.stickers.size > 0;
  const busy = state.converting || state.waSyncing;
  els.btnConvert.disabled = !hasStickers || busy;
  els.btnClear.disabled = !hasStickers || busy;
  els.btnWaSync.disabled = !hasStickers || !state.waRunning || !state.waAuthenticated || busy;
}

function renderPacks() {
  if (!state.packs || state.packs.length === 0) {
    els.packsPanel.classList.add("hidden");
    return;
  }
  els.packsPanel.classList.remove("hidden");
  els.packsList.innerHTML = "";
  for (const p of state.packs) {
    const a = document.createElement("a");
    a.className = "pack-chip";
    a.href = `/api/media/pack/${encodeURIComponent(p.filename)}`;
    a.download = p.filename;
    const countText = p.count ? `${p.count} · ` : "";
    a.innerHTML = `${p.filename} <span>${countText}${fmtBytes(p.bytes)}</span>`;
    els.packsList.appendChild(a);
  }
}

function render() {
  const list = Array.from(state.stickers.values());
  const animCount = list.filter((s) => s.is_animated).length;
  const staticCount = list.length - animCount;
  const doneCount = list.filter((s) => s.status === "done").length;

  els.countAll.textContent = list.length;
  els.countAnim.textContent = animCount;
  els.countStatic.textContent = staticCount;

  els.btnDownloadZip.classList.toggle("disabled", doneCount === 0);
  syncButtons();
  renderPacks();

  const filtered = list.filter((s) => {
    if (state.filter === "animated") return s.is_animated;
    if (state.filter === "static") return !s.is_animated;
    return true;
  });

  els.emptyState.classList.toggle("hidden", list.length > 0);
  els.stickerGrid.innerHTML = "";

  for (const s of filtered) {
    const card = document.createElement("div");
    card.className = "card";

    const isVideo = /\.(mp4|webm|mov)$/i.test(s.filename || "");
    const previewUrl = s.whatsapp_webp_name
      ? `/api/media/webp/${encodeURIComponent(s.whatsapp_webp_name)}`
      : `/api/media/raw/${encodeURIComponent(s.filename)}`;

    const mediaHtml = isVideo && !s.whatsapp_webp_name
      ? `<video src="${previewUrl}" autoplay loop muted playsinline></video>`
      : `<img src="${previewUrl}" alt="" loading="lazy" />`;

    const starHtml = s.wa_synced
      ? `<span class="star-badge" title="${s.wa_favorited ? "Added to WhatsApp Favorites" : "Sent to WhatsApp"}">★</span>`
      : "";

    let rightHtml = `<span>${fmtBytes(s.raw_bytes)}</span>`;
    if (s.status === "done") {
      rightHtml = `<a class="size-link" href="/api/media/webp/${encodeURIComponent(s.whatsapp_webp_name)}" download="${s.whatsapp_webp_name}">${fmtBytes(s.whatsapp_webp_bytes)} ✓</a>`;
    } else if (s.status === "converting") {
      rightHtml = `<span>...</span>`;
    } else if (s.status === "error") {
      rightHtml = `<span class="size-err" title="${s.error || ""}">Error</span>`;
    }

    card.innerHTML = `
      <div class="card-preview">
        ${starHtml}
        <button class="card-del" title="Remove">×</button>
        ${mediaHtml}
      </div>
      <div class="card-foot">
        <span class="tag ${s.is_animated ? "anim" : ""}">${s.is_animated ? "Animated" : "Static"}</span>
        ${rightHtml}
      </div>
    `;
    card.querySelector(".card-del").addEventListener("click", () => deleteSticker(s.id));
    els.stickerGrid.appendChild(card);
  }
}

async function deleteSticker(id) {
  await fetch(`/api/stickers/${encodeURIComponent(id)}`, { method: "DELETE" });
  state.stickers.delete(id);
  render();
}

async function uploadFiles(fileList) {
  if (!fileList || !fileList.length) return;
  const fd = new FormData();
  for (const f of fileList) fd.append("files", f);
  const res = await fetch("/api/upload", { method: "POST", body: fd });
  const data = await res.json();
  if (data.ok) {
    toast(`Added ${data.added} sticker(s)`);
    for (const s of data.stickers || []) state.stickers.set(s.id, s);
    render();
  }
}

async function startAutoScroll(mode) {
  try {
    const res = await fetch("/api/tiktok/autoscroll/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode }),
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Could not start auto-scroll");
    }
    setAutoScrollState(true, mode === "all_chats" ? "Scanning all chats..." : "Scrolling chat...");
  } catch (e) {
    toast(e.message, "err");
  }
}

els.btnLaunch.addEventListener("click", async () => {
  els.btnLaunch.disabled = true;
  try {
    const res = await fetch("/api/tiktok/launch", { method: "POST" });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Launch failed");
    }
    setBrowserState(true);
    toast("TikTok opened. Open a chat and click Auto-Scroll Chat.");
  } catch (e) {
    toast(e.message, "err");
  } finally {
    els.btnLaunch.disabled = false;
  }
});

els.btnAutoChat.addEventListener("click", () => startAutoScroll("chat"));
els.btnAutoAll.addEventListener("click", () => startAutoScroll("all_chats"));
els.btnStopScroll.addEventListener("click", async () => {
  await fetch("/api/tiktok/autoscroll/stop", { method: "POST" });
  setAutoScrollState(false);
});
els.btnClose.addEventListener("click", async () => {
  await fetch("/api/tiktok/close", { method: "POST" });
  setBrowserState(false);
});

els.btnWaLaunch.addEventListener("click", async () => {
  els.btnWaLaunch.disabled = true;
  try {
    const res = await fetch("/api/whatsapp/launch", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Could not open WhatsApp Web");
    setWaState(data);
    toast(data.authenticated ? "WhatsApp Web ready!" : "WhatsApp Web opened. Scan the QR code to link.");
  } catch (e) {
    toast(e.message, "err");
  } finally {
    els.btnWaLaunch.disabled = false;
  }
});

els.btnWaClose.addEventListener("click", async () => {
  const res = await fetch("/api/whatsapp/close", { method: "POST" });
  setWaState(await res.json());
});

els.btnWaSync.addEventListener("click", async () => {
  els.progressWrap.classList.remove("hidden");
  els.progressFill.style.width = "0%";
  els.progressPct.textContent = "0%";
  els.progressText.textContent = "Preparing stickers & connecting to WhatsApp Web...";
  els.btnWaSync.disabled = true;

  try {
    const res = await fetch("/api/whatsapp/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force_resync: false }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "WhatsApp sync failed");
    setWaState(data);
    if (data.queued === 0) {
      els.progressWrap.classList.add("hidden");
      toast("All stickers are already synced to WhatsApp Favorites!");
    } else {
      els.progressText.textContent = `Syncing 0 / ${data.queued} to WhatsApp Favorites...`;
    }
  } catch (e) {
    els.progressWrap.classList.add("hidden");
    toast(e.message, "err");
  } finally {
    syncButtons();
  }
});

els.btnWaStop.addEventListener("click", async () => {
  const res = await fetch("/api/whatsapp/sync/stop", { method: "POST" });
  setWaState(await res.json());
  toast("WhatsApp sync stopped");
});

els.btnUpload.addEventListener("click", () => els.fileInput.click());
els.fileInput.addEventListener("change", (e) => {
  uploadFiles(e.target.files);
  e.target.value = "";
});

// Page-wide drag and drop
let dragDepth = 0;
window.addEventListener("dragenter", (e) => {
  e.preventDefault();
  dragDepth++;
  els.dropOverlay.classList.remove("hidden");
});
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("dragleave", () => {
  dragDepth = Math.max(0, dragDepth - 1);
  if (dragDepth === 0) els.dropOverlay.classList.add("hidden");
});
window.addEventListener("drop", (e) => {
  e.preventDefault();
  dragDepth = 0;
  els.dropOverlay.classList.add("hidden");
  uploadFiles(e.dataTransfer.files);
});

els.filterTabs.addEventListener("click", (e) => {
  const btn = e.target.closest(".tab");
  if (!btn) return;
  els.filterTabs.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
  btn.classList.add("active");
  state.filter = btn.dataset.filter;
  render();
});

els.btnConvert.addEventListener("click", async () => {
  state.converting = true;
  els.progressWrap.classList.remove("hidden");
  els.progressFill.style.width = "0%";
  els.progressPct.textContent = "0%";
  els.progressText.textContent = "Converting...";
  render();

  try {
    const res = await fetch("/api/convert", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const data = await res.json();
    state.packs = data.packs || [];
    toast(`Saved ${data.converted} sticker(s) and ${state.packs.length} pack(s) to Downloads`);
  } catch (e) {
    toast("Conversion failed", "err");
  } finally {
    state.converting = false;
    render();
  }
});

els.btnClear.addEventListener("click", async () => {
  await fetch("/api/stickers/clear", { method: "POST" });
  state.stickers.clear();
  state.packs = [];
  els.progressWrap.classList.add("hidden");
  render();
});

els.btnOpenFolder.addEventListener("click", async () => {
  const res = await fetch("/api/open-folder", { method: "POST" });
  if (!res.ok) toast("Could not open folder", "err");
});

els.btnHowTo.addEventListener("click", () => els.howToModal.classList.remove("hidden"));
els.btnCloseModal.addEventListener("click", () => els.howToModal.classList.add("hidden"));
els.howToModal.addEventListener("click", (e) => {
  if (e.target === els.howToModal) els.howToModal.classList.add("hidden");
});

function connectSSE() {
  const es = new EventSource("/api/events");
  es.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "sticker_added") {
        state.stickers.set(msg.data.id, msg.data);
        scheduleRender();
      } else if (msg.type === "sticker_deleted") {
        state.stickers.delete(msg.data.id);
        render();
      } else if (msg.type === "cleared") {
        state.stickers.clear();
        state.packs = [];
        render();
      } else if (msg.type === "browser_status") {
        setBrowserState(!!msg.data.running);
      } else if (msg.type === "wa_status") {
        setWaState(msg.data);
      } else if (msg.type === "autoscroll_status") {
        const { running, message, captured } = msg.data;
        const label = `${message} (${captured ?? state.stickers.size} captured)`;
        setAutoScrollState(!!running, label);
        if (!running && message) {
          toast(label);
          render();
        }
      } else if (msg.type === "convert_progress") {
        const { current, total, sticker } = msg.data;
        state.stickers.set(sticker.id, sticker);
        const pct = Math.round((current / Math.max(1, total)) * 100);
        els.progressWrap.classList.remove("hidden");
        els.progressFill.style.width = `${pct}%`;
        els.progressPct.textContent = `${pct}%`;
        els.progressText.textContent = `Converting ${current} / ${total}`;
        scheduleRender();
      } else if (msg.type === "convert_complete") {
        const { converted, total, packs } = msg.data;
        if (packs) state.packs = packs;
        els.progressFill.style.width = "100%";
        els.progressPct.textContent = "100%";
        els.progressText.textContent = `Saved ${converted} / ${total} sticker(s)`;
        render();
      } else if (msg.type === "wa_sync_progress") {
        const { running, current, total, synced, favorited, failed, sticker, stopped } = msg.data;
        if (sticker) state.stickers.set(sticker.id, sticker);
        const pct = Math.round((current / Math.max(1, total)) * 100);
        els.progressWrap.classList.remove("hidden");
        els.progressFill.style.width = `${pct}%`;
        els.progressPct.textContent = `${pct}%`;
        if (running) {
          els.progressText.textContent = `Syncing to WhatsApp Favorites: ${current} / ${total} (${favorited} favorited)`;
          scheduleRender();
        } else {
          const prefix = stopped ? "Sync stopped" : "Done";
          els.progressText.textContent = `${prefix}: ${synced} sent, ${favorited} added to Favorites${failed ? `, ${failed} failed` : ""}.`;
          toast(els.progressText.textContent);
          render();
        }
      }
    } catch (_) {}
  };
  es.onerror = () => {
    es.close();
    setTimeout(connectSSE, 2000);
  };
}

async function init() {
  const [infoRes, listRes] = await Promise.all([fetch("/api/info"), fetch("/api/stickers")]);
  const info = await infoRes.json();
  const list = await listRes.json();
  els.outputPath.textContent = info.output_dir;
  state.packs = list.packs || info.packs || [];
  setBrowserState(!!info.browser_running);
  setAutoScrollState(!!info.autoscrolling);
  setWaState(info.whatsapp || list.whatsapp);
  for (const s of list.stickers || []) state.stickers.set(s.id, s);
  render();
  connectSSE();
}

init();
