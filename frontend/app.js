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

// Incremental DOM card cache so animated stickers never flicker on progress updates
const cardMap = new Map();
let renderTimer = null;
let clearConfirmTimer = null;

function scheduleRender() {
  if (renderTimer) return;
  renderTimer = setTimeout(() => {
    renderTimer = null;
    render();
  }, 100);
}

const els = {
  browserPill: document.getElementById("browserPill"),
  browserPillText: document.getElementById("browserPillText"),
  waPill: document.getElementById("waPill"),
  waPillText: document.getElementById("waPillText"),
  step1Num: document.getElementById("step1Num"),
  step2Num: document.getElementById("step2Num"),
  nextHint: document.getElementById("nextHint"),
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
  packsSummaryText: document.getElementById("packsSummaryText"),
  packsList: document.getElementById("packsList"),
  filterTabs: document.getElementById("filterTabs"),
  countAll: document.getElementById("countAll"),
  countAnim: document.getElementById("countAnim"),
  countStatic: document.getElementById("countStatic"),
  countSynced: document.getElementById("countSynced"),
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

async function apiRequest(url, options = {}) {
  const res = await fetch(url, options);
  const text = await res.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch (_) {}
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

function toast(msg, kind = "ok") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  els.toastContainer.appendChild(el);
  setTimeout(() => el.remove(), 4000);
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
  updateWorkflowUI();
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
  updateWorkflowUI();
}

function setAutoScrollState(running, message = "") {
  state.autoscrolling = running;
  els.btnStopScroll.classList.toggle("hidden", !running);
  els.scrollBanner.classList.toggle("hidden", !running);
  if (message) els.scrollBannerText.textContent = message;
  updateWorkflowUI();
}

function updateWorkflowUI() {
  const count = state.stickers.size;
  const hasStickers = count > 0;
  const busy = state.converting || state.waSyncing;

  const canScroll = state.browserRunning && !state.autoscrolling;
  els.btnAutoChat.disabled = !canScroll;
  els.btnAutoAll.disabled = !canScroll;
  els.btnConvert.disabled = !hasStickers || busy;
  els.btnClear.disabled = !hasStickers || busy;
  els.btnWaSync.disabled = !hasStickers || !state.waRunning || !state.waAuthenticated || busy;

  // Step completion indicators
  els.step1Num.textContent = hasStickers ? "✓" : "1";
  els.step1Num.classList.toggle("done", hasStickers);

  const syncedAll = hasStickers && Array.from(state.stickers.values()).every((s) => s.wa_synced);
  els.step2Num.textContent = syncedAll ? "✓" : "2";
  els.step2Num.classList.toggle("done", syncedAll);

  // Contextual next-step guidance
  if (state.autoscrolling || state.converting || state.waSyncing) {
    els.nextHint.classList.add("hidden");
  } else {
    els.nextHint.classList.remove("hidden");
    if (!hasStickers && !state.browserRunning) {
      els.nextHint.innerHTML = "Next: Click <strong>Connect TikTok</strong> (or drag &amp; drop sticker files anywhere on this page).";
    } else if (!hasStickers && state.browserRunning) {
      els.nextHint.innerHTML = "Next: Open any chat in TikTok and click <strong>Auto-Scroll Chat</strong> or <strong>Scan All Chats</strong>.";
    } else if (!state.waRunning) {
      els.nextHint.innerHTML = `Collected <strong>${count}</strong> sticker(s). Next: Click <strong>Connect WhatsApp</strong> to sync them to your Favorites.`;
    } else if (!state.waAuthenticated) {
      els.nextHint.innerHTML = "Next: Scan the QR code in the WhatsApp Web window to link your account.";
    } else if (!syncedAll) {
      els.nextHint.innerHTML = "Ready! Click <strong>Sync to Favorites</strong> to send and favorite every sticker automatically.";
    } else {
      els.nextHint.innerHTML = "All stickers are synced to your WhatsApp Favorites on PC &amp; phone.";
    }
  }
}

function renderPacks() {
  if (!state.packs || state.packs.length === 0) {
    els.packsPanel.classList.add("hidden");
    return;
  }
  els.packsPanel.classList.remove("hidden");
  els.packsSummaryText.textContent = `Backup .wastickers Packs (${state.packs.length})`;
  els.packsList.textContent = "";

  for (const p of state.packs) {
    const a = document.createElement("a");
    a.className = "pack-chip";
    a.href = `/api/media/pack/${encodeURIComponent(p.filename)}`;
    a.download = p.filename;

    const nameText = document.createTextNode(p.filename + " ");
    const meta = document.createElement("span");
    meta.textContent = `${p.count ? `${p.count} · ` : ""}${fmtBytes(p.bytes)}`;
    a.append(nameText, meta);
    els.packsList.appendChild(a);
  }
}

function createOrUpdateCard(s) {
  let entry = cardMap.get(s.id);
  const previewUrl = s.whatsapp_webp_name
    ? `/api/media/webp/${encodeURIComponent(s.whatsapp_webp_name)}`
    : `/api/media/raw/${encodeURIComponent(s.filename)}`;
  const isVideo = /\.(mp4|webm|mov)$/i.test(s.filename || "") && !s.whatsapp_webp_name;

  if (!entry) {
    const card = document.createElement("div");
    card.className = "card";
    card.dataset.id = s.id;

    const preview = document.createElement("div");
    preview.className = "card-preview";

    const star = document.createElement("span");
    star.className = "star-badge hidden";
    star.textContent = "★";

    const del = document.createElement("button");
    del.className = "card-del";
    del.title = "Remove";
    del.textContent = "×";
    del.addEventListener("click", () => deleteSticker(s.id));

    const media = document.createElement(isVideo ? "video" : "img");
    if (isVideo) {
      media.autoplay = true;
      media.loop = true;
      media.muted = true;
      media.playsInline = true;
    } else {
      media.alt = "";
      media.loading = "lazy";
    }
    media.src = previewUrl;

    preview.append(star, del, media);

    const foot = document.createElement("div");
    foot.className = "card-foot";

    const tag = document.createElement("span");
    tag.className = "tag";

    const right = document.createElement("span");
    foot.append(tag, right);
    card.append(preview, foot);

    entry = { card, preview, star, media, tag, right, url: previewUrl, isVideo };
    cardMap.set(s.id, entry);
  }

  // Only swap media element/src if the URL actually changed (prevents GIF/WebP flicker!)
  if (entry.url !== previewUrl || entry.isVideo !== isVideo) {
    const nextMedia = document.createElement(isVideo ? "video" : "img");
    if (isVideo) {
      nextMedia.autoplay = true;
      nextMedia.loop = true;
      nextMedia.muted = true;
      nextMedia.playsInline = true;
    } else {
      nextMedia.alt = "";
      nextMedia.loading = "lazy";
    }
    nextMedia.src = previewUrl;
    entry.media.replaceWith(nextMedia);
    entry.media = nextMedia;
    entry.url = previewUrl;
    entry.isVideo = isVideo;
  }

  // Star badge
  entry.star.classList.toggle("hidden", !s.wa_synced);
  if (s.wa_synced) {
    entry.star.title = s.wa_favorited ? "Added to WhatsApp Favorites" : "Sent to WhatsApp";
  }

  // Type tag
  entry.tag.textContent = s.is_animated ? "Animated" : "Static";
  entry.tag.className = `tag${s.is_animated ? " anim" : ""}`;

  // Status / size link
  entry.right.textContent = "";
  if (s.status === "done" && s.whatsapp_webp_name) {
    const link = document.createElement("a");
    link.className = "size-link";
    link.href = `/api/media/webp/${encodeURIComponent(s.whatsapp_webp_name)}`;
    link.download = s.whatsapp_webp_name;
    link.textContent = `${fmtBytes(s.whatsapp_webp_bytes)} ✓`;
    entry.right.appendChild(link);
  } else if (s.status === "converting") {
    entry.right.textContent = "...";
  } else if (s.status === "error") {
    const err = document.createElement("span");
    err.className = "size-err";
    err.title = s.error || "Conversion failed";
    err.textContent = "Error";
    entry.right.appendChild(err);
  } else {
    entry.right.textContent = fmtBytes(s.raw_bytes);
  }

  return entry.card;
}

function render() {
  const list = Array.from(state.stickers.values());
  const animCount = list.filter((s) => s.is_animated).length;
  const staticCount = list.length - animCount;
  const syncedCount = list.filter((s) => s.wa_synced).length;
  const doneCount = list.filter((s) => s.status === "done").length;

  els.countAll.textContent = list.length;
  els.countAnim.textContent = animCount;
  els.countStatic.textContent = staticCount;
  els.countSynced.textContent = syncedCount;

  els.btnDownloadZip.classList.toggle("disabled", doneCount === 0);
  updateWorkflowUI();
  renderPacks();

  // Prune removed cards from cache
  for (const [id, entry] of cardMap.entries()) {
    if (!state.stickers.has(id)) {
      entry.card.remove();
      cardMap.delete(id);
    }
  }

  els.emptyState.classList.toggle("hidden", list.length > 0);

  const visibleIds = new Set();
  for (const s of list) {
    const show =
      state.filter === "all" ||
      (state.filter === "animated" && s.is_animated) ||
      (state.filter === "static" && !s.is_animated) ||
      (state.filter === "synced" && !!s.wa_synced);

    const card = createOrUpdateCard(s);
    if (show) {
      visibleIds.add(s.id);
      card.classList.remove("hidden");
      if (!card.parentElement) {
        els.stickerGrid.appendChild(card);
      }
    } else {
      card.classList.add("hidden");
    }
  }
}

async function deleteSticker(id) {
  try {
    await apiRequest(`/api/stickers/${encodeURIComponent(id)}`, { method: "DELETE" });
    state.stickers.delete(id);
    render();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function uploadFiles(fileList) {
  if (!fileList || !fileList.length) return;
  const fd = new FormData();
  for (const f of fileList) fd.append("files", f);
  try {
    const data = await apiRequest("/api/upload", { method: "POST", body: fd });
    toast(`Added ${data.added} sticker(s)`);
    for (const s of data.stickers || []) state.stickers.set(s.id, s);
    render();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function startAutoScroll(mode) {
  try {
    await apiRequest("/api/tiktok/autoscroll/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode }),
    });
    setAutoScrollState(true, mode === "all_chats" ? "Scanning all chats..." : "Scrolling chat...");
  } catch (e) {
    toast(e.message, "err");
  }
}

// Event listeners
els.btnLaunch.addEventListener("click", async () => {
  els.btnLaunch.disabled = true;
  try {
    await apiRequest("/api/tiktok/launch", { method: "POST" });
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
  try {
    await apiRequest("/api/tiktok/autoscroll/stop", { method: "POST" });
    setAutoScrollState(false);
  } catch (e) {
    toast(e.message, "err");
  }
});
els.btnClose.addEventListener("click", async () => {
  try {
    await apiRequest("/api/tiktok/close", { method: "POST" });
    setBrowserState(false);
  } catch (e) {
    toast(e.message, "err");
  }
});

els.btnWaLaunch.addEventListener("click", async () => {
  els.btnWaLaunch.disabled = true;
  try {
    const data = await apiRequest("/api/whatsapp/launch", { method: "POST" });
    setWaState(data);
    toast(data.authenticated ? "WhatsApp Web ready." : "WhatsApp Web opened. Scan the QR code to link.");
  } catch (e) {
    toast(e.message, "err");
  } finally {
    els.btnWaLaunch.disabled = false;
  }
});

els.btnWaClose.addEventListener("click", async () => {
  try {
    const data = await apiRequest("/api/whatsapp/close", { method: "POST" });
    setWaState(data);
  } catch (e) {
    toast(e.message, "err");
  }
});

els.btnWaSync.addEventListener("click", async () => {
  els.progressWrap.classList.remove("hidden");
  els.progressFill.style.width = "0%";
  els.progressPct.textContent = "0%";
  els.progressText.textContent = "Preparing stickers & connecting to WhatsApp Web...";
  els.btnWaSync.disabled = true;

  try {
    const data = await apiRequest("/api/whatsapp/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force_resync: false }),
    });
    setWaState(data);
    if (data.queued === 0) {
      els.progressWrap.classList.add("hidden");
      toast("All stickers are already synced to WhatsApp Favorites.");
    } else {
      els.progressText.textContent = `Syncing 0 / ${data.queued} to WhatsApp Favorites...`;
    }
  } catch (e) {
    els.progressWrap.classList.add("hidden");
    toast(e.message, "err");
  } finally {
    updateWorkflowUI();
  }
});

els.btnWaStop.addEventListener("click", async () => {
  try {
    const data = await apiRequest("/api/whatsapp/sync/stop", { method: "POST" });
    setWaState(data);
    toast("WhatsApp sync stopped.");
  } catch (e) {
    toast(e.message, "err");
  }
});

els.btnConvert.addEventListener("click", async () => {
  state.converting = true;
  els.progressWrap.classList.remove("hidden");
  els.progressFill.style.width = "0%";
  els.progressPct.textContent = "0%";
  els.progressText.textContent = "Converting...";
  updateWorkflowUI();

  try {
    const data = await apiRequest("/api/convert", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    state.packs = data.packs || [];
    toast(`Saved ${data.converted} sticker(s) and ${state.packs.length} pack(s) to Downloads.`);
  } catch (e) {
    toast(e.message, "err");
  } finally {
    state.converting = false;
    render();
  }
});

// Two-click Clear confirmation (no jarring browser dialog)
function resetClearButton() {
  if (clearConfirmTimer) {
    clearTimeout(clearConfirmTimer);
    clearConfirmTimer = null;
  }
  els.btnClear.dataset.confirm = "";
  els.btnClear.textContent = "Clear All";
  els.btnClear.classList.remove("btn-danger");
  els.btnClear.classList.add("btn-ghost");
}

els.btnClear.addEventListener("click", async () => {
  if (els.btnClear.dataset.confirm !== "yes") {
    els.btnClear.dataset.confirm = "yes";
    els.btnClear.textContent = "Confirm Clear?";
    els.btnClear.classList.remove("btn-ghost");
    els.btnClear.classList.add("btn-danger");
    clearConfirmTimer = setTimeout(resetClearButton, 3000);
    return;
  }
  resetClearButton();
  try {
    await apiRequest("/api/stickers/clear", { method: "POST" });
    state.stickers.clear();
    state.packs = [];
    els.progressWrap.classList.add("hidden");
    render();
    toast("Cleared all stickers.");
  } catch (e) {
    toast(e.message, "err");
  }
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

els.btnOpenFolder.addEventListener("click", async () => {
  try {
    await apiRequest("/api/open-folder", { method: "POST" });
  } catch (e) {
    toast(e.message, "err");
  }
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
          els.progressText.textContent = `Syncing to Favorites: ${current} / ${total} (${favorited} favorited)`;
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
  try {
    const [info, list] = await Promise.all([apiRequest("/api/info"), apiRequest("/api/stickers")]);
    els.outputPath.textContent = info.output_dir;
    state.packs = list.packs || info.packs || [];
    setBrowserState(!!info.browser_running);
    setAutoScrollState(!!info.autoscrolling);
    setWaState(info.whatsapp || list.whatsapp);
    for (const s of list.stickers || []) state.stickers.set(s.id, s);
    render();
  } catch (e) {
    toast("Failed to connect to local backend", "err");
  }
  connectSSE();
}

init();
