import {
  apiFetch,
  apiUrl,
  editorUrlFor,
  ensureSession,
  getMaxFileBytes,
  getSessionToken,
  saveSessionToken,
} from "./api.js";

const ALLOWED_EXTENSIONS = new Set([".mp3", ".wav", ".mp4", ".m4a", ".aac", ".flac", ".ogg"]);
const ACTIVE_JOB_KEY = "audixa_active_job";

const LANGUAGE_LABELS = {
  auto: "Auto-detect (Hinglish / Mixed)",
  en: "English",
  hi: "Hindi",
  hinglish: "Hinglish (experimental)",
  mr: "Marathi",
};

const MODE_LABELS = {
  speech: "General (Speech, Podcast, Lecture, etc.)",
  song: "Song / Lyrics (Vocals & Music)",
};

const el = {
  homeView: document.getElementById("home-view"),
  processingView: document.getElementById("processing-view"),
  fileInput: document.getElementById("file-input"),
  dropZone: document.getElementById("drop-zone"),
  fileSummary: document.getElementById("file-summary"),
  selectedFileName: document.getElementById("selected-file-name"),
  selectedFileSize: document.getElementById("selected-file-size"),
  changeFileBtn: document.getElementById("change-file-btn"),
  removeFileBtn: document.getElementById("remove-file-btn"),
  uploadError: document.getElementById("upload-error"),
  languageSelect: document.getElementById("language-select"),
  modeSelect: document.getElementById("mode-select"),
  generateBtn: document.getElementById("generate-btn"),
  procFileName: document.getElementById("proc-file-name"),
  procFileMeta: document.getElementById("proc-file-meta"),
  procPct: document.getElementById("proc-pct"),
  procTrack: document.getElementById("proc-track"),
  procFill: document.getElementById("proc-fill"),
  procElapsed: document.getElementById("proc-elapsed"),
  procEta: document.getElementById("proc-eta"),
  procError: document.getElementById("proc-error"),
  retryOptions: document.getElementById("retry-options"),
  retryLanguageSelect: document.getElementById("retry-language-select"),
  retryModeSelect: document.getElementById("retry-mode-select"),
  procActions: document.getElementById("proc-actions"),
  retryJobBtn: document.getElementById("retry-job-btn"),
  chooseAnotherBtn: document.getElementById("choose-another-btn"),
  procSettingLanguage: document.getElementById("proc-setting-language"),
  procSettingMode: document.getElementById("proc-setting-mode"),
  recentFeaturedSlot: document.getElementById("recent-featured-slot"),
  recentAllList: document.getElementById("recent-all-list"),
};

let selectedFile = null;
let selectedFileSizeBytes = null;
let currentJobId = null;
let pollTimer = null;
let elapsedTimer = null;
let processingStartMs = null;
let isSubmitting = false;
let historyItems = [];
let showAllRecordings = false;

function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  const units = ["B", "KB", "MB", "GB"];
  let idx = 0;
  let value = bytes;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  return `${value.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}

function formatDurationShort(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return "--:--";
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function formatElapsedHuman(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "0m 00s";
  const total = Math.round(seconds);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}m ${String(s).padStart(2, "0")}s`;
}

function getFileExtensionLabel(filename) {
  const idx = (filename || "").lastIndexOf(".");
  return idx >= 0 ? filename.slice(idx + 1).toUpperCase() : "MEDIA";
}

function showUploadError(msg) {
  if (!msg) {
    el.uploadError.textContent = "";
    el.uploadError.classList.add("hidden");
  } else {
    el.uploadError.textContent = msg;
    el.uploadError.classList.remove("hidden");
  }
}

function clearSelectedFile() {
  selectedFile = null;
  selectedFileSizeBytes = null;
  el.fileInput.value = "";
  el.fileSummary.classList.add("hidden");
  el.dropZone.classList.remove("hidden");
  el.generateBtn.disabled = true;
  showUploadError("");
}

function validateAndSelectFile(file) {
  showUploadError("");
  if (!file) return;

  const dotIdx = file.name.lastIndexOf(".");
  const ext = dotIdx >= 0 ? file.name.slice(dotIdx).toLowerCase() : "";
  if (!ALLOWED_EXTENSIONS.has(ext)) {
    clearSelectedFile();
    showUploadError("Unsupported file type. Allowed formats: MP3, WAV, MP4, M4A, AAC, FLAC, OGG.");
    return;
  }

  if (file.size <= 0) {
    clearSelectedFile();
    showUploadError("Selected file is empty (0 bytes).");
    return;
  }

  const maxBytes = getMaxFileBytes();
  if (file.size > maxBytes) {
    clearSelectedFile();
    const maxMb = Math.max(1, Math.round(maxBytes / (1024 * 1024)));
    showUploadError(`Selected file exceeds the ${maxMb} MiB size limit.`);
    return;
  }

  selectedFile = file;
  selectedFileSizeBytes = file.size;
  el.selectedFileName.textContent = file.name;
  el.selectedFileName.title = file.name;
  el.selectedFileSize.textContent = `${getFileExtensionLabel(file.name)} • ${formatBytes(file.size)}`;
  el.dropZone.classList.add("hidden");
  el.fileSummary.classList.remove("hidden");
  el.generateBtn.disabled = false;
}

function stopElapsedClock() {
  if (elapsedTimer !== null) {
    clearInterval(elapsedTimer);
    elapsedTimer = null;
  }
}

function startElapsedClock(initialElapsedSec = 0) {
  stopElapsedClock();
  processingStartMs = Date.now() - Math.max(0, initialElapsedSec) * 1000;
  const renderElapsed = () => {
    const sec = Math.max(0, (Date.now() - processingStartMs) / 1000);
    el.procElapsed.textContent = `Elapsed time: ${formatElapsedHuman(sec)}`;
  };
  renderElapsed();
  elapsedTimer = setInterval(renderElapsed, 1000);
}

function stopPolling() {
  if (pollTimer !== null) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

const CHECK_SVG = `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>`;

function setTimelineState(activeStep, isAllDone = false) {
  const order = ["preparing", "transcribing", "chapters", "workspace"];
  const activeIdx = isAllDone ? order.length : order.indexOf(activeStep);

  document.querySelectorAll("#stage-timeline .stage-step").forEach((stepEl) => {
    const key = stepEl.dataset.step;
    const idx = order.indexOf(key);
    const marker = stepEl.querySelector(".stage-marker");
    const badge = stepEl.querySelector(".stage-badge");

    stepEl.classList.remove("done", "active", "pending");
    if (activeIdx >= 0 && idx < activeIdx) {
      stepEl.classList.add("done");
      marker.innerHTML = CHECK_SVG;
      badge.textContent = "Completed";
    } else if (idx === activeIdx && !isAllDone) {
      stepEl.classList.add("active");
      marker.textContent = "";
      badge.textContent = "In progress";
    } else {
      stepEl.classList.add("pending");
      marker.textContent = "";
      badge.textContent = "";
    }
  });
}

function setProgressBar(determinatePct, indeterminate) {
  if (indeterminate) {
    el.procTrack.classList.add("indeterminate");
    el.procFill.style.width = "";
    el.procTrack.removeAttribute("aria-valuenow");
    el.procPct.textContent = "•••";
  } else {
    el.procTrack.classList.remove("indeterminate");
    const clamped = Math.max(0, Math.min(100, Math.round(determinatePct)));
    el.procFill.style.width = `${clamped}%`;
    el.procTrack.setAttribute("aria-valuenow", String(clamped));
    el.procPct.textContent = `${clamped}%`;
  }
}

function updateProcessingMetaBanner(filename, duration, sizeBytes) {
  el.procFileName.textContent = filename || "Selected recording";
  el.procFileName.title = filename || "";
  const parts = [getFileExtensionLabel(filename)];
  if (Number.isFinite(duration) && duration > 0) {
    parts.push(formatDurationShort(duration));
  }
  if (Number.isFinite(sizeBytes) && sizeBytes > 0) {
    parts.push(formatBytes(sizeBytes));
  }
  el.procFileMeta.textContent = parts.join(" • ");
}

function showProcessingScreen(fileName, language, mode, initialElapsed = 0) {
  el.homeView.classList.add("hidden");
  el.processingView.classList.remove("hidden");
  updateProcessingMetaBanner(fileName, null, selectedFileSizeBytes);
  el.procSettingLanguage.textContent = LANGUAGE_LABELS[language] || language || "Auto-detect";
  el.procSettingMode.textContent = MODE_LABELS[mode] || mode || "General";
  el.procError.classList.add("hidden");
  el.procError.textContent = "";
  el.retryOptions.classList.add("hidden");
  el.procActions.classList.add("hidden");
  el.procEta.classList.add("hidden");
  el.procEta.textContent = "";
  startElapsedClock(initialElapsed);
  renderRecentRecordings();
}

function returnToHomeScreen() {
  stopPolling();
  stopElapsedClock();
  currentJobId = null;
  isSubmitting = false;
  sessionStorage.removeItem(ACTIVE_JOB_KEY);
  const url = new URL(window.location.href);
  url.searchParams.delete("job");
  window.history.replaceState({}, "", url.toString());

  el.processingView.classList.add("hidden");
  el.homeView.classList.remove("hidden");
  el.generateBtn.disabled = !selectedFile;
  renderRecentRecordings();
}

function renderStatusPayload(data) {
  updateProcessingMetaBanner(data.original_name, data.duration, selectedFileSizeBytes);

  const langKey = data.detected_language || data.requested_language || "auto";
  if (data.detected_language && data.requested_language === "auto") {
    el.procSettingLanguage.textContent = `Auto-detect (${data.detected_language})`;
  } else {
    el.procSettingLanguage.textContent = LANGUAGE_LABELS[data.requested_language] || langKey;
  }
  el.procSettingMode.textContent = MODE_LABELS[data.mode] || data.mode || "General";

  if (typeof data.elapsed_seconds === "number" && data.status !== "completed") {
    processingStartMs = Date.now() - data.elapsed_seconds * 1000;
    el.procElapsed.textContent = `Elapsed time: ${formatElapsedHuman(data.elapsed_seconds)}`;
  }

  if (typeof data.eta_seconds === "number" && data.eta_seconds > 0 && data.stage === "transcribing") {
    el.procEta.textContent = `Est. remaining: ~${formatElapsedHuman(data.eta_seconds)}`;
    el.procEta.classList.remove("hidden");
  } else {
    el.procEta.classList.add("hidden");
  }

  if (data.status === "queued" || (data.status === "processing" && (data.stage === "preparing" || data.stage === "loading_model"))) {
    setTimelineState("preparing");
    setProgressBar(0, true);
    return false;
  }

  if (data.status === "processing" && data.stage === "transcribing") {
    setTimelineState("transcribing");
    const pct = typeof data.progress === "number" ? data.progress : 0;
    setProgressBar(pct, false);
    return false;
  }

  if (data.status === "processing" && data.stage === "chapters") {
    setTimelineState("chapters");
    setProgressBar(96, false);
    return false;
  }

  if (data.status === "completed") {
    stopElapsedClock();
    setTimelineState("workspace", true);
    setProgressBar(100, false);
    el.procEta.classList.add("hidden");
    sessionStorage.removeItem(ACTIVE_JOB_KEY);
    window.location.href = editorUrlFor(data.id || currentJobId);
    return true;
  }

  if (data.status === "no_speech" || data.status === "failed") {
    stopElapsedClock();
    setProgressBar(0, false);
    el.procPct.textContent = "—";
    el.procEta.classList.add("hidden");
    el.procError.textContent =
      data.error ||
      (data.status === "no_speech"
        ? "No recognizable speech was found. Try a different language or audio type."
        : "Transcription failed. Please retry or choose another file.");
    el.procError.classList.remove("hidden");
    el.retryLanguageSelect.value = data.requested_language || "auto";
    el.retryModeSelect.value = data.mode || "speech";
    el.retryOptions.classList.remove("hidden");
    el.retryJobBtn.classList.remove("hidden");
    el.procActions.classList.remove("hidden");
    sessionStorage.removeItem(ACTIVE_JOB_KEY);
    refreshHistory();
    return true;
  }

  return false;
}

async function pollJobStatus(jobId) {
  stopPolling();
  currentJobId = jobId;
  try {
    const resp = await apiFetch(`/api/status/${encodeURIComponent(jobId)}`);
    if (!resp.ok) {
      if (resp.status === 404 || resp.status === 403 || resp.status === 401) {
        returnToHomeScreen();
        showUploadError(
          resp.status === 403
            ? "You do not have permission to access this recording."
            : "Saved recording could not be found."
        );
        return;
      }
      throw new Error(`Status check failed (${resp.status})`);
    }
    const data = await resp.json();
    const isTerminal = renderStatusPayload(data);
    if (!isTerminal && currentJobId === jobId) {
      pollTimer = setTimeout(() => pollJobStatus(jobId), 400);
    }
  } catch (_err) {
    if (currentJobId === jobId) {
      pollTimer = setTimeout(() => pollJobStatus(jobId), 1500);
    }
  }
}

function startPollingJob(jobId, fileName, lang = "auto", mode = "speech") {
  currentJobId = jobId;
  sessionStorage.setItem(ACTIVE_JOB_KEY, jobId);
  const url = new URL(window.location.href);
  url.searchParams.set("job", jobId);
  window.history.replaceState({}, "", url.toString());

  showProcessingScreen(fileName, lang, mode, 0);
  setTimelineState("preparing");
  setProgressBar(0, true);
  pollJobStatus(jobId);
}

async function submitUpload() {
  if (!selectedFile || isSubmitting) return;
  isSubmitting = true;
  el.generateBtn.disabled = true;
  showUploadError("");

  const lang = el.languageSelect.value;
  const mode = el.modeSelect.value;

  const formData = new FormData();
  formData.append("file", selectedFile);
  formData.append("language", lang);
  formData.append("mode", mode);

  showProcessingScreen(selectedFile.name, lang, mode, 0);
  setTimelineState("preparing");
  setProgressBar(0, false);

  const sessionToken = await ensureSession().catch(() => getSessionToken());

  const xhr = new XMLHttpRequest();
  xhr.open("POST", apiUrl("/upload"), true);
  if (sessionToken) {
    xhr.setRequestHeader("X-Audixa-Session", sessionToken);
  }

  xhr.upload.onprogress = (event) => {
    if (event.lengthComputable && event.total > 0) {
      const pct = (event.loaded / event.total) * 100;
      setProgressBar(pct, false);
    }
  };

  xhr.onload = () => {
    isSubmitting = false;
    let payload = {};
    try {
      payload = JSON.parse(xhr.responseText || "{}");
    } catch (_e) {
      payload = {};
    }

    if (xhr.status === 202 && payload.id) {
      if (payload.session_token) {
        saveSessionToken(payload.session_token);
      }
      setProgressBar(0, true);
      currentJobId = payload.id;
      sessionStorage.setItem(ACTIVE_JOB_KEY, payload.id);
      const url = new URL(window.location.href);
      url.searchParams.set("job", payload.id);
      window.history.replaceState({}, "", url.toString());
      refreshHistory();
      pollJobStatus(payload.id);
      return;
    }

    stopElapsedClock();
    const errMsg = payload?.error?.message || `Upload rejected (${xhr.status}).`;
    setProgressBar(0, false);
    el.procPct.textContent = "—";
    el.procError.textContent = errMsg;
    el.procError.classList.remove("hidden");
    el.retryJobBtn.classList.add("hidden");
    el.retryOptions.classList.add("hidden");
    el.procActions.classList.remove("hidden");
  };

  xhr.onerror = () => {
    isSubmitting = false;
    stopElapsedClock();
    setProgressBar(0, false);
    el.procPct.textContent = "—";
    el.procError.textContent = "Could not connect to the transcription server.";
    el.procError.classList.remove("hidden");
    el.retryJobBtn.classList.add("hidden");
    el.retryOptions.classList.add("hidden");
    el.procActions.classList.remove("hidden");
  };

  xhr.send(formData);
}

async function retryCurrentJob() {
  if (!currentJobId) return;
  el.retryJobBtn.disabled = true;
  el.procError.classList.add("hidden");
  const lang = el.retryLanguageSelect.value;
  const mode = el.retryModeSelect.value;
  try {
    const resp = await apiFetch(`/api/retry/${encodeURIComponent(currentJobId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ language: lang, mode }),
    });
    const payload = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      el.procError.textContent = payload?.error?.message || "Could not retry this recording.";
      el.procError.classList.remove("hidden");
      return;
    }
    el.retryOptions.classList.add("hidden");
    el.procActions.classList.add("hidden");
    startPollingJob(currentJobId, el.procFileName.textContent, lang, mode);
    refreshHistory();
  } finally {
    el.retryJobBtn.disabled = false;
  }
}

const MUSIC_SVG = `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>`;

function renderRecentRecordings() {
  const isProcessingVisible = !el.processingView.classList.contains("hidden");
  // On Screen 2, show only existing completed recordings (never the currently processing job).
  const visibleItems = isProcessingVisible
    ? historyItems.filter((item) => item.status === "completed" && item.id !== currentJobId)
    : historyItems;

  const completed = visibleItems.filter((item) => item.status === "completed");
  const featured = completed[0] || visibleItems[0] || null;

  el.recentFeaturedSlot.textContent = "";
  if (!featured) {
    const empty = document.createElement("div");
    empty.className = "recent-empty";
    empty.textContent = isProcessingVisible
      ? "No prior completed recordings yet."
      : "No previous recordings yet. Upload an audio or video file to get started.";
    el.recentFeaturedSlot.appendChild(empty);
    el.recentAllList.classList.add("hidden");
    return;
  }

  const left = document.createElement("div");
  left.className = "recent-featured-left";

  const iconBox = document.createElement("span");
  iconBox.className = "icon-box";
  iconBox.innerHTML = MUSIC_SVG;

  const info = document.createElement("div");
  info.style.minWidth = "0";

  const name = document.createElement("div");
  name.className = "recent-featured-name";
  name.textContent = featured.original_name;
  name.title = featured.original_name;

  const meta = document.createElement("div");
  meta.className = "recent-featured-meta tabular";
  const statusLabel = featured.status === "completed" ? "Transcribed" : String(featured.status || "").replace("_", " ");
  meta.textContent = `${statusLabel} • ${formatDurationShort(featured.duration)}`;

  info.append(name, meta);
  left.append(iconBox, info);

  const actions = document.createElement("div");
  actions.className = "recent-featured-actions";

  if (visibleItems.length > 1) {
    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "btn btn-sm";
    toggleBtn.textContent = showAllRecordings ? "Hide list" : `All (${visibleItems.length})`;
    toggleBtn.addEventListener("click", () => {
      showAllRecordings = !showAllRecordings;
      renderRecentRecordings();
    });
    actions.appendChild(toggleBtn);
  }

  if (featured.status === "completed") {
    const openLink = document.createElement("a");
    openLink.className = "btn btn-soft btn-sm";
    openLink.href = editorUrlFor(featured.id);
    openLink.textContent = "Open →";
    actions.appendChild(openLink);
  } else {
    const openBtn = document.createElement("button");
    openBtn.className = "btn btn-soft btn-sm js-open-job";
    openBtn.type = "button";
    openBtn.dataset.id = featured.id;
    openBtn.textContent = "Open →";
    actions.appendChild(openBtn);
  }

  el.recentFeaturedSlot.append(left, actions);

  // Expanded full list
  el.recentAllList.textContent = "";
  if (showAllRecordings && visibleItems.length > 0) {
    el.recentAllList.classList.remove("hidden");
    for (const item of visibleItems) {
      const row = document.createElement("div");
      row.className = "history-row";

      const rowMain = document.createElement("div");
      rowMain.className = "history-row-main";

      const smIcon = document.createElement("span");
      smIcon.className = "icon-box icon-box-sm";
      smIcon.innerHTML = MUSIC_SVG;

      const textWrap = document.createElement("div");
      textWrap.style.minWidth = "0";

      const rowTitle = document.createElement("div");
      rowTitle.className = "history-row-title";
      rowTitle.textContent = item.original_name;
      rowTitle.title = item.original_name;

      const rowMeta = document.createElement("div");
      rowMeta.className = "history-row-meta tabular";
      const lbl = item.status === "completed" ? "Transcribed" : String(item.status || "").replace("_", " ");
      rowMeta.textContent = `${lbl} • ${formatDurationShort(item.duration)} • ${(item.created_at || "").slice(0, 10)}`;

      textWrap.append(rowTitle, rowMeta);
      rowMain.append(smIcon, textWrap);

      const rowActions = document.createElement("div");
      rowActions.className = "history-row-actions";

      if (item.status === "completed") {
        const a = document.createElement("a");
        a.className = "btn btn-soft btn-sm";
        a.href = editorUrlFor(item.id);
        a.textContent = "Open →";
        rowActions.appendChild(a);
      } else {
        const b = document.createElement("button");
        b.className = "btn btn-soft btn-sm js-open-job";
        b.type = "button";
        b.dataset.id = item.id;
        b.textContent = "Details";
        rowActions.appendChild(b);
      }

      if (item.status !== "queued" && item.status !== "processing") {
        const del = document.createElement("button");
        del.className = "btn btn-sm btn-danger-outline js-delete-job";
        del.type = "button";
        del.dataset.id = item.id;
        del.dataset.name = item.original_name;
        del.textContent = "Delete";
        rowActions.appendChild(del);
      }

      row.append(rowMain, rowActions);
      el.recentAllList.appendChild(row);
    }
  } else {
    el.recentAllList.classList.add("hidden");
  }
}

async function refreshHistory() {
  try {
    const resp = await apiFetch("/api/history");
    if (!resp.ok) return;
    const data = await resp.json();
    historyItems = data.items || [];
    renderRecentRecordings();
  } catch (_err) {
    // Keep existing list on transient error.
  }
}

async function deleteSession(id, name) {
  const confirmed = window.confirm(
    `Delete "${name}"? This permanently removes the transcript, chapters, and local audio files.`
  );
  if (!confirmed) return;

  const resp = await apiFetch(`/api/transcript/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
  if (resp.status === 204) {
    if (currentJobId === id) {
      returnToHomeScreen();
    }
    await refreshHistory();
  } else {
    const data = await resp.json().catch(() => ({}));
    window.alert(data?.error?.message || "Could not delete this recording.");
  }
}

// Event Listeners
el.dropZone.addEventListener("click", () => el.fileInput.click());
el.dropZone.addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    el.fileInput.click();
  }
});
el.dropZone.addEventListener("dragover", (e) => {
  e.preventDefault();
  el.dropZone.classList.add("drag-over");
});
el.dropZone.addEventListener("dragleave", () => {
  el.dropZone.classList.remove("drag-over");
});
el.dropZone.addEventListener("drop", (e) => {
  e.preventDefault();
  el.dropZone.classList.remove("drag-over");
  const file = e.dataTransfer?.files?.[0];
  if (file) validateAndSelectFile(file);
});

el.fileInput.addEventListener("change", () => {
  const file = el.fileInput.files?.[0];
  if (file) validateAndSelectFile(file);
});

el.changeFileBtn.addEventListener("click", () => el.fileInput.click());
el.removeFileBtn.addEventListener("click", clearSelectedFile);
el.generateBtn.addEventListener("click", submitUpload);
el.retryJobBtn.addEventListener("click", retryCurrentJob);
el.chooseAnotherBtn.addEventListener("click", () => {
  clearSelectedFile();
  returnToHomeScreen();
});

document.getElementById("recent-recordings").addEventListener("click", (e) => {
  const openBtn = e.target.closest(".js-open-job");
  if (openBtn) {
    const id = openBtn.dataset.id;
    const item = historyItems.find((h) => h.id === id);
    startPollingJob(id, item ? item.original_name : "Recording", item?.requested_language || "auto", item?.mode || "speech");
    return;
  }
  const delBtn = e.target.closest(".js-delete-job");
  if (delBtn) {
    deleteSession(delBtn.dataset.id, delBtn.dataset.name || "recording");
  }
});

// Wire top nav "Recordings" to expand and scroll to Recent Recordings
document.querySelectorAll(".js-nav-recordings").forEach((link) => {
  link.addEventListener("click", (e) => {
    e.preventDefault();
    showAllRecordings = true;
    renderRecentRecordings();
    document.getElementById("recent-recordings")?.scrollIntoView({ behavior: "smooth" });
  });
});

// Toggle button rendered server-side on initial load
const initialToggleBtn = document.getElementById("toggle-all-recordings-btn");
if (initialToggleBtn) {
  initialToggleBtn.addEventListener("click", () => {
    showAllRecordings = true;
    renderRecentRecordings();
  });
}

// Initial hydration
(async function initUploadPortal() {
  await ensureSession().catch(() => {});
  const maxMb = Math.max(1, Math.round(getMaxFileBytes() / (1024 * 1024)));
  const limitNoteEl = document.querySelector(".limit-note");
  if (limitNoteEl && maxMb !== 100) {
    limitNoteEl.textContent = `Max ${maxMb} MiB • Up to 60 minutes`;
  }
  await refreshHistory();

  const urlParams = new URLSearchParams(window.location.search);
  const initialJobId = urlParams.get("job") || sessionStorage.getItem(ACTIVE_JOB_KEY);
  if (initialJobId) {
    startPollingJob(initialJobId, "Resuming recording...");
  }
})();
