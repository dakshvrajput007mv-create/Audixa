import WaveSurfer from "../vendor/wavesurfer.esm.js";
import { apiFetch, apiUrl, ensureSession } from "./api.js";

function resolveTranscriptId() {
  const fromData = (document.body.dataset.transcriptId || "").trim();
  if (fromData && !fromData.includes("{{")) return fromData;
  const fromQuery = (new URLSearchParams(window.location.search).get("id") || "").trim();
  if (fromQuery) return fromQuery;
  const match = window.location.pathname.match(/\/editor\/([0-9a-f-]{36})\/?$/i);
  return match ? match[1] : "";
}

const transcriptId = resolveTranscriptId();

const LANGUAGE_NAMES = {
  auto: "Auto-detect",
  en: "English",
  hi: "Hindi",
  hinglish: "Hinglish",
  mr: "Marathi",
};

const el = {
  loading: document.getElementById("editor-loading"),
  loadError: document.getElementById("editor-load-error"),
  workspace: document.getElementById("editor-workspace"),
  uploadNewLink: document.getElementById("upload-new-link"),
  editorFilename: document.getElementById("editor-filename"),
  workspaceSubmeta: document.getElementById("workspace-submeta"),
  saveStatusPill: document.getElementById("save-status-pill"),
  saveCheckIcon: document.getElementById("save-check-icon"),
  saveStatusText: document.getElementById("save-status-text"),
  openRetranscribeBtn: document.getElementById("open-retranscribe-btn"),
  retranscribeModal: document.getElementById("retranscribe-modal"),
  retranscribeLang: document.getElementById("retranscribe-lang"),
  retranscribeMode: document.getElementById("retranscribe-mode"),
  retranscribeConfirmBtn: document.getElementById("retranscribe-confirm-btn"),
  exportMenuBtn: document.getElementById("export-menu-btn"),
  exportMenu: document.getElementById("export-menu"),
  waveform: document.getElementById("waveform"),
  chapterMarkersBar: document.getElementById("chapter-markers-bar"),
  nativeAudio: document.getElementById("native-audio"),
  currentTime: document.getElementById("current-time"),
  totalTime: document.getElementById("total-time"),
  skipBackBtn: document.getElementById("skip-back-btn"),
  playPauseBtn: document.getElementById("play-pause-btn"),
  skipFwdBtn: document.getElementById("skip-fwd-btn"),
  playIcon: document.getElementById("play-icon"),
  pauseIcon: document.getElementById("pause-icon"),
  speedSelect: document.getElementById("speed-select"),
  muteBtn: document.getElementById("mute-btn"),
  volumeSlider: document.getElementById("volume-slider"),
  addChapterBtn: document.getElementById("add-chapter-btn"),
  chaptersMenuBtn: document.getElementById("chapters-menu-btn"),
  chaptersMenu: document.getElementById("chapters-menu"),
  regenChaptersBtn: document.getElementById("regen-chapters-btn"),
  saveChaptersMenuBtn: document.getElementById("save-chapters-menu-btn"),
  addChapterForm: document.getElementById("add-chapter-form"),
  newChapterTitle: document.getElementById("new-chapter-title"),
  cancelAddChapterBtn: document.getElementById("cancel-add-chapter-btn"),
  chaptersStatus: document.getElementById("chapters-status"),
  chaptersList: document.getElementById("chapters-list"),
  matchCount: document.getElementById("match-count"),
  searchInput: document.getElementById("search-input"),
  clearSearchBtn: document.getElementById("clear-search-btn"),
  searchNav: document.getElementById("search-nav"),
  prevMatchBtn: document.getElementById("prev-match-btn"),
  nextMatchBtn: document.getElementById("next-match-btn"),
  followPlaybackToggle: document.getElementById("follow-playback-toggle"),
  copyTranscriptBtn: document.getElementById("copy-transcript-btn"),
  saveTranscriptBtn: document.getElementById("save-transcript-btn"),
  transcriptStatus: document.getElementById("transcript-status"),
  segmentsList: document.getElementById("segments-list"),
};

let transcriptData = null;
let segments = [];
let chapters = [];
let dirtySegments = new Map();
let chaptersDirty = false;
let editingSegmentId = null;
let editingChapterId = null;
let openMenuEl = null;
let searchQuery = "";
let matchElements = [];
let currentMatchIndex = -1;
let followPlayback = true;
let activeSegmentId = null;
let activeChapterId = null;
let isSaving = false;

let ws = null;
let usingNativeFallback = false;
let lastVolume = 1;

const DOTS_SVG = `<svg class="icon icon-sm" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg>`;

function formatTime(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "00:00";
  const total = Math.floor(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) {
    return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function showToast(targetEl, message, isError = false) {
  if (!message) {
    targetEl.textContent = "";
    targetEl.classList.add("hidden");
    targetEl.classList.remove("error");
    return;
  }
  targetEl.textContent = message;
  targetEl.classList.remove("hidden");
  targetEl.classList.toggle("error", isError);
}

function hasUnsavedChanges() {
  return dirtySegments.size > 0 || chaptersDirty || editingSegmentId !== null || editingChapterId !== null;
}

function updateSaveButtons() {
  const dirty = dirtySegments.size > 0 || chaptersDirty;
  el.saveTranscriptBtn.disabled = isSaving || dirtySegments.size === 0;
  el.exportMenuBtn.disabled = isSaving;

  el.saveStatusPill.classList.remove("saved", "dirty");
  if (isSaving) {
    el.saveCheckIcon.classList.add("hidden");
    el.saveStatusText.textContent = "Saving...";
  } else if (dirty) {
    el.saveStatusPill.classList.add("dirty");
    el.saveCheckIcon.classList.add("hidden");
    el.saveStatusText.textContent = "Unsaved changes — Save";
  } else {
    el.saveStatusPill.classList.add("saved");
    el.saveCheckIcon.classList.remove("hidden");
    el.saveStatusText.textContent = "Saved";
  }
}

function closeAllRowMenus() {
  if (openMenuEl) {
    openMenuEl.classList.add("hidden");
    openMenuEl = null;
  }
  el.chaptersMenu.classList.add("hidden");
  el.chaptersMenuBtn.setAttribute("aria-expanded", "false");
  el.exportMenu.classList.add("hidden");
  el.exportMenuBtn.setAttribute("aria-expanded", "false");
}

function getCurrentTimeSeconds() {
  if (usingNativeFallback) return el.nativeAudio.currentTime || 0;
  if (ws) return ws.getCurrentTime() || 0;
  return 0;
}

function getDurationSeconds() {
  if (transcriptData && transcriptData.duration > 0) return transcriptData.duration;
  if (usingNativeFallback) return el.nativeAudio.duration || 0;
  if (ws) return ws.getDuration() || 0;
  return 0;
}

function updatePlayButtonUI(playing) {
  el.playIcon.classList.toggle("hidden", playing);
  el.pauseIcon.classList.toggle("hidden", !playing);
}

function seekTo(seconds) {
  const dur = getDurationSeconds();
  const target = Math.max(0, Math.min(dur || seconds, seconds));
  if (usingNativeFallback) {
    el.nativeAudio.currentTime = target;
  } else if (ws) {
    ws.setTime(target);
  }
  syncPlaybackUI(target);
}

function togglePlayPause() {
  if (usingNativeFallback) {
    if (el.nativeAudio.paused) el.nativeAudio.play();
    else el.nativeAudio.pause();
  } else if (ws) {
    ws.playPause();
  }
}

function findSegmentAtTime(t) {
  let lo = 0;
  let hi = segments.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const seg = segments[mid];
    if (t < seg.start) hi = mid - 1;
    else if (t >= seg.end) lo = mid + 1;
    else return seg;
  }
  return null;
}

function findChapterAtTime(t) {
  let match = null;
  for (const ch of chapters) {
    if (t >= ch.start) match = ch;
    else break;
  }
  return match;
}

function updateActiveHighlights(t) {
  const seg = findSegmentAtTime(t);
  const nextSegId = seg ? seg.id : null;

  if (nextSegId !== activeSegmentId) {
    if (activeSegmentId) {
      const prevEl = el.segmentsList.querySelector(`[data-segment-id="${CSS.escape(activeSegmentId)}"]`);
      if (prevEl) prevEl.classList.remove("active");
    }
    activeSegmentId = nextSegId;
    if (activeSegmentId) {
      const curEl = el.segmentsList.querySelector(`[data-segment-id="${CSS.escape(activeSegmentId)}"]`);
      if (curEl) {
        curEl.classList.add("active");
        const searchActive = searchQuery.trim().length > 0;
        if (followPlayback && editingSegmentId === null && !searchActive) {
          curEl.scrollIntoView({ block: "nearest", behavior: "smooth" });
        }
      }
    }
  }

  const ch = findChapterAtTime(t);
  const nextChId = ch ? ch.id : null;
  if (nextChId !== activeChapterId) {
    if (activeChapterId) {
      const prevCh = el.chaptersList.querySelector(`[data-chapter-id="${CSS.escape(activeChapterId)}"]`);
      if (prevCh) prevCh.classList.remove("active");
      const prevTick = el.chapterMarkersBar.querySelector(`[data-chapter-id="${CSS.escape(activeChapterId)}"]`);
      if (prevTick) prevTick.classList.remove("active");
    }
    activeChapterId = nextChId;
    if (activeChapterId) {
      const curCh = el.chaptersList.querySelector(`[data-chapter-id="${CSS.escape(activeChapterId)}"]`);
      if (curCh) curCh.classList.add("active");
      const curTick = el.chapterMarkersBar.querySelector(`[data-chapter-id="${CSS.escape(activeChapterId)}"]`);
      if (curTick) curTick.classList.add("active");
    }
  }
}

function syncPlaybackUI(t) {
  el.currentTime.textContent = formatTime(t);
  updateActiveHighlights(t);
}

function buildHighlightedTextNode(text, query) {
  const container = document.createDocumentFragment();
  const normalizedQuery = query.trim().normalize("NFC").toLocaleLowerCase();
  if (!normalizedQuery) {
    container.appendChild(document.createTextNode(text));
    return { fragment: container, marks: [] };
  }

  const normText = text.normalize("NFC");
  const lowerText = normText.toLocaleLowerCase();
  let cursor = 0;
  const marks = [];

  while (cursor < normText.length) {
    const idx = lowerText.indexOf(normalizedQuery, cursor);
    if (idx === -1) {
      container.appendChild(document.createTextNode(normText.slice(cursor)));
      break;
    }
    if (idx > cursor) {
      container.appendChild(document.createTextNode(normText.slice(cursor, idx)));
    }
    const mark = document.createElement("mark");
    mark.textContent = normText.slice(idx, idx + normalizedQuery.length);
    container.appendChild(mark);
    marks.push(mark);
    cursor = idx + normalizedQuery.length;
  }
  return { fragment: container, marks };
}

function focusMatchAt(index) {
  matchElements.forEach((m) => m.classList.remove("current-match"));
  el.segmentsList.querySelectorAll(".search-current").forEach((c) => c.classList.remove("search-current"));
  if (matchElements.length === 0) {
    currentMatchIndex = -1;
    return;
  }
  currentMatchIndex = ((index % matchElements.length) + matchElements.length) % matchElements.length;
  const target = matchElements[currentMatchIndex];
  target.classList.add("current-match");
  const card = target.closest(".segment-row");
  if (card) card.classList.add("search-current");
  target.scrollIntoView({ block: "center", behavior: "smooth" });
  el.matchCount.textContent = `${currentMatchIndex + 1} / ${matchElements.length} matches`;
}

function renderSegments() {
  el.segmentsList.textContent = "";
  const query = searchQuery.trim().normalize("NFC").toLocaleLowerCase();
  matchElements = [];
  let visibleCount = 0;

  for (const seg of segments) {
    const textValue = seg.text || "";
    const normLower = textValue.normalize("NFC").toLocaleLowerCase();
    if (query && !normLower.includes(query)) continue;

    visibleCount += 1;
    const row = document.createElement("article");
    row.className = "segment-row";
    if (seg.id === activeSegmentId) row.classList.add("active");
    row.dataset.segmentId = seg.id;

    const gutter = document.createElement("div");
    gutter.className = "segment-gutter";

    const timeBtn = document.createElement("button");
    timeBtn.type = "button";
    timeBtn.className = "time-pill tabular";
    timeBtn.textContent = formatTime(seg.start);
    timeBtn.title = `Seek to ${formatTime(seg.start)} – ${formatTime(seg.end)}`;
    timeBtn.addEventListener("click", () => {
      if (editingSegmentId === seg.id) return;
      seekTo(seg.start);
    });
    gutter.appendChild(timeBtn);

    if (seg.review) {
      const reviewBadge = document.createElement("span");
      reviewBadge.className = "review-flag";
      reviewBadge.textContent = "Review";
      reviewBadge.title = "Flagged for manual review";
      gutter.appendChild(reviewBadge);
    }

    const body = document.createElement("div");
    body.className = "segment-body";

    if (editingSegmentId === seg.id) {
      const editorBox = document.createElement("div");
      editorBox.className = "segment-editor";

      const textarea = document.createElement("textarea");
      textarea.className = "segment-textarea";
      textarea.value = seg.text;
      textarea.setAttribute("aria-label", "Edit transcript segment text");

      const actions = document.createElement("div");
      actions.className = "segment-editor-actions";

      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-sm";
      cancelBtn.textContent = "Cancel";
      cancelBtn.addEventListener("click", () => {
        editingSegmentId = null;
        updateSaveButtons();
        renderSegments();
      });

      const applyBtn = document.createElement("button");
      applyBtn.type = "button";
      applyBtn.className = "btn btn-primary btn-sm";
      applyBtn.textContent = "Apply";

      const applyDraft = () => {
        const updated = textarea.value.trim();
        if (!updated) {
          showToast(el.transcriptStatus, "Segment text cannot be empty.", true);
          textarea.focus();
          return;
        }
        if (updated !== seg.text) {
          seg.text = updated;
          dirtySegments.set(seg.id, updated);
          showToast(el.transcriptStatus, "Draft updated. Click 'Save transcript' or 'Save' in the header.");
        }
        editingSegmentId = null;
        updateSaveButtons();
        renderSegments();
      };

      applyBtn.addEventListener("click", applyDraft);
      textarea.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
          e.preventDefault();
          applyDraft();
        } else if (e.key === "Escape") {
          e.preventDefault();
          editingSegmentId = null;
          updateSaveButtons();
          renderSegments();
        }
      });

      actions.append(cancelBtn, applyBtn);
      editorBox.append(textarea, actions);
      body.appendChild(editorBox);
    } else {
      const p = document.createElement("p");
      p.className = "segment-text";
      const { fragment, marks } = buildHighlightedTextNode(textValue, searchQuery);
      matchElements.push(...marks);
      p.appendChild(fragment);
      p.addEventListener("click", () => {
        if (editingSegmentId !== null) return;
        seekTo(seg.start);
      });
      body.appendChild(p);
    }

    const menuWrap = document.createElement("div");
    menuWrap.className = "menu-wrapper";

    if (editingSegmentId !== seg.id) {
      const dotsBtn = document.createElement("button");
      dotsBtn.type = "button";
      dotsBtn.className = "btn-icon";
      dotsBtn.innerHTML = DOTS_SVG;
      dotsBtn.setAttribute("aria-label", `Actions for segment at ${formatTime(seg.start)}`);

      const menu = document.createElement("div");
      menu.className = "dropdown-menu hidden";
      menu.setAttribute("role", "menu");

      const editItem = document.createElement("button");
      editItem.type = "button";
      editItem.className = "dropdown-item";
      editItem.textContent = "Edit text";
      editItem.addEventListener("click", (e) => {
        e.stopPropagation();
        closeAllRowMenus();
        editingSegmentId = seg.id;
        updateSaveButtons();
        renderSegments();
        const ta = el.segmentsList.querySelector(`[data-segment-id="${CSS.escape(seg.id)}"] textarea`);
        if (ta) ta.focus();
      });

      const seekItem = document.createElement("button");
      seekItem.type = "button";
      seekItem.className = "dropdown-item";
      seekItem.textContent = `Seek to ${formatTime(seg.start)}`;
      seekItem.addEventListener("click", (e) => {
        e.stopPropagation();
        closeAllRowMenus();
        seekTo(seg.start);
      });

      menu.append(editItem, seekItem);
      dotsBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        const wasOpen = !menu.classList.contains("hidden");
        closeAllRowMenus();
        if (!wasOpen) {
          menu.classList.remove("hidden");
          openMenuEl = menu;
        }
      });

      menuWrap.append(dotsBtn, menu);
    }

    row.append(gutter, body, menuWrap);
    el.segmentsList.appendChild(row);
  }

  if (visibleCount === 0) {
    const empty = document.createElement("div");
    empty.className = "recent-empty";
    empty.style.padding = "24px 8px";
    empty.textContent = query ? "No matching transcript lines found." : "No transcript segments available.";
    el.segmentsList.appendChild(empty);
  }

  if (query) {
    el.searchNav.classList.toggle("hidden", matchElements.length === 0);
    if (matchElements.length > 0) {
      focusMatchAt(0);
    } else {
      currentMatchIndex = -1;
      el.matchCount.textContent = "0 matches";
    }
  } else {
    el.searchNav.classList.add("hidden");
    currentMatchIndex = -1;
    el.matchCount.textContent = `${segments.length} segments`;
  }
}

function renderWaveformChapterMarkers() {
  el.chapterMarkersBar.textContent = "";
  const dur = getDurationSeconds();
  if (!dur || dur <= 0 || chapters.length === 0) return;

  for (const ch of chapters) {
    const pct = Math.max(0, Math.min(100, (ch.start / dur) * 100));
    const tick = document.createElement("button");
    tick.type = "button";
    tick.className = "waveform-marker-tick";
    if (ch.id === activeChapterId) tick.classList.add("active");
    tick.dataset.chapterId = ch.id;
    tick.style.left = `${pct}%`;
    tick.title = `${formatTime(ch.start)} — ${ch.title}`;
    tick.setAttribute("aria-label", `Jump to chapter ${ch.title} at ${formatTime(ch.start)}`);
    tick.addEventListener("click", () => seekTo(ch.start));
    el.chapterMarkersBar.appendChild(tick);
  }
}

function recomputeChapterBounds() {
  chapters.sort((a, b) => a.start - b.start);
  const dur = getDurationSeconds();
  for (let i = 0; i < chapters.length; i += 1) {
    chapters[i].end = i + 1 < chapters.length ? chapters[i + 1].start : dur;
  }
}

function renderChapters() {
  el.chaptersList.textContent = "";
  if (chapters.length === 0) {
    const empty = document.createElement("div");
    empty.className = "recent-empty";
    empty.style.padding = "16px 4px";
    empty.textContent = "No chapter markers yet.";
    el.chaptersList.appendChild(empty);
    renderWaveformChapterMarkers();
    return;
  }

  for (const ch of chapters) {
    const row = document.createElement("div");
    row.className = "chapter-row";
    if (ch.id === activeChapterId) row.classList.add("active");
    row.dataset.chapterId = ch.id;

    const timeBtn = document.createElement("button");
    timeBtn.type = "button";
    timeBtn.className = "time-pill tabular";
    timeBtn.textContent = formatTime(ch.start);
    timeBtn.title = "Seek to chapter";
    timeBtn.addEventListener("click", () => seekTo(ch.start));
    row.appendChild(timeBtn);

    if (editingChapterId === ch.id) {
      const input = document.createElement("input");
      input.type = "text";
      input.className = "chapter-edit-input";
      input.maxLength = 100;
      input.value = ch.title;
      input.setAttribute("aria-label", "Chapter title");

      const saveRename = () => {
        const cleaned = input.value.trim();
        if (!cleaned) {
          showToast(el.chaptersStatus, "Chapter title cannot be empty.", true);
          input.focus();
          return;
        }
        if (cleaned !== ch.title) {
          ch.title = cleaned;
          chaptersDirty = true;
          showToast(el.chaptersStatus, "Chapter updated. Click Save to persist.");
        }
        editingChapterId = null;
        updateSaveButtons();
        renderChapters();
      };

      const cancelRename = () => {
        editingChapterId = null;
        updateSaveButtons();
        renderChapters();
      };

      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          saveRename();
        } else if (e.key === "Escape") {
          e.preventDefault();
          cancelRename();
        }
      });

      const okBtn = document.createElement("button");
      okBtn.type = "button";
      okBtn.className = "btn btn-primary btn-sm";
      okBtn.textContent = "OK";
      okBtn.addEventListener("click", saveRename);

      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-sm";
      cancelBtn.textContent = "Cancel";
      cancelBtn.addEventListener("click", cancelRename);

      row.append(input, okBtn, cancelBtn);
      queueMicrotask(() => input.focus());
    } else {
      const titleBtn = document.createElement("button");
      titleBtn.type = "button";
      titleBtn.className = "chapter-title-btn";
      titleBtn.textContent = ch.title;
      titleBtn.addEventListener("click", () => seekTo(ch.start));

      const menuWrap = document.createElement("div");
      menuWrap.className = "menu-wrapper";

      const dotsBtn = document.createElement("button");
      dotsBtn.type = "button";
      dotsBtn.className = "btn-icon";
      dotsBtn.innerHTML = DOTS_SVG;
      dotsBtn.setAttribute("aria-label", `Actions for chapter ${ch.title}`);

      const menu = document.createElement("div");
      menu.className = "dropdown-menu hidden";
      menu.setAttribute("role", "menu");

      const renameItem = document.createElement("button");
      renameItem.type = "button";
      renameItem.className = "dropdown-item";
      renameItem.textContent = "Rename chapter";
      renameItem.addEventListener("click", (e) => {
        e.stopPropagation();
        closeAllRowMenus();
        editingChapterId = ch.id;
        updateSaveButtons();
        renderChapters();
      });
      menu.appendChild(renameItem);

      if (ch.start > 0.05) {
        const deleteItem = document.createElement("button");
        deleteItem.type = "button";
        deleteItem.className = "dropdown-item danger";
        deleteItem.textContent = "Delete chapter";
        deleteItem.addEventListener("click", (e) => {
          e.stopPropagation();
          closeAllRowMenus();
          chapters = chapters.filter((item) => item.id !== ch.id);
          recomputeChapterBounds();
          chaptersDirty = true;
          updateSaveButtons();
          showToast(el.chaptersStatus, "Chapter removed. Click Save to persist.");
          renderChapters();
        });
        menu.appendChild(deleteItem);
      }

      dotsBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        const wasOpen = !menu.classList.contains("hidden");
        closeAllRowMenus();
        if (!wasOpen) {
          menu.classList.remove("hidden");
          openMenuEl = menu;
        }
      });

      menuWrap.append(dotsBtn, menu);
      row.append(titleBtn, menuWrap);
    }

    el.chaptersList.appendChild(row);
  }
  renderWaveformChapterMarkers();
}

async function saveTranscriptEdits() {
  if (dirtySegments.size === 0 || isSaving) return true;
  isSaving = true;
  updateSaveButtons();
  showToast(el.transcriptStatus, "Saving transcript edits...");

  const updates = Array.from(dirtySegments.entries()).map(([id, text]) => ({ id, text }));
  try {
    const resp = await apiFetch(`/api/transcript/${encodeURIComponent(transcriptId)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ segments: updates }),
    });
    const payload = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      showToast(el.transcriptStatus, payload?.error?.message || "Failed to save transcript edits.", true);
      return false;
    }
    segments = payload.segments || segments;
    dirtySegments.clear();
    showToast(el.transcriptStatus, "Transcript saved.");
    renderSegments();
    return true;
  } catch (_err) {
    showToast(el.transcriptStatus, "Network error while saving transcript.", true);
    return false;
  } finally {
    isSaving = false;
    updateSaveButtons();
  }
}

async function saveChapterEdits() {
  if (!chaptersDirty || isSaving) return true;
  isSaving = true;
  updateSaveButtons();
  showToast(el.chaptersStatus, "Saving chapters...");

  try {
    const resp = await apiFetch(`/api/chapters/${encodeURIComponent(transcriptId)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        chapters: chapters.map((ch) => ({ id: ch.id, start: ch.start, title: ch.title })),
      }),
    });
    const payload = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      showToast(el.chaptersStatus, payload?.error?.message || "Failed to save chapters.", true);
      return false;
    }
    chapters = payload.chapters || chapters;
    chaptersDirty = false;
    showToast(el.chaptersStatus, "Chapters saved.");
    renderChapters();
    return true;
  } catch (_err) {
    showToast(el.chaptersStatus, "Network error while saving chapters.", true);
    return false;
  } finally {
    isSaving = false;
    updateSaveButtons();
  }
}

async function saveAllPendingEdits() {
  if (dirtySegments.size > 0) {
    const ok = await saveTranscriptEdits();
    if (!ok) return false;
  }
  if (chaptersDirty) {
    const ok = await saveChapterEdits();
    if (!ok) return false;
  }
  return true;
}

function activateNativeFallback(audioUrl) {
  if (usingNativeFallback) return;
  usingNativeFallback = true;
  if (ws) {
    try { ws.destroy(); } catch (_e) {}
    ws = null;
  }
  el.waveform.classList.add("hidden");
  el.nativeAudio.src = audioUrl;
  el.nativeAudio.classList.remove("hidden");
  el.playPauseBtn.disabled = false;
  el.skipBackBtn.disabled = false;
  el.skipFwdBtn.disabled = false;

  el.nativeAudio.addEventListener("timeupdate", () => syncPlaybackUI(el.nativeAudio.currentTime || 0));
  el.nativeAudio.addEventListener("seeking", () => syncPlaybackUI(el.nativeAudio.currentTime || 0));
  el.nativeAudio.addEventListener("play", () => updatePlayButtonUI(true));
  el.nativeAudio.addEventListener("pause", () => updatePlayButtonUI(false));
  el.nativeAudio.addEventListener("ended", () => updatePlayButtonUI(false));
}

function initPlayer(data) {
  if (ws) {
    ws.destroy();
    ws = null;
  }
  usingNativeFallback = false;
  el.waveform.classList.remove("hidden");
  el.nativeAudio.classList.add("hidden");

  const resolvedAudioUrl = apiUrl(data.audio_url);
  const options = {
    container: "#waveform",
    url: resolvedAudioUrl,
    waveColor: "#B9BFAA",
    progressColor: "#71804A",
    cursorColor: "#192B16",
    cursorWidth: 2,
    barWidth: 2,
    barGap: 2,
    height: 88,
    normalize: true,
  };

  if (Array.isArray(data.peaks) && data.peaks.length > 0 && data.duration > 0) {
    options.peaks = data.peaks;
    options.duration = data.duration;
  }

  try {
    ws = WaveSurfer.create(options);
  } catch (_err) {
    activateNativeFallback(resolvedAudioUrl);
    return;
  }

  ws.on("ready", () => {
    el.playPauseBtn.disabled = false;
    el.skipBackBtn.disabled = false;
    el.skipFwdBtn.disabled = false;
    el.totalTime.textContent = formatTime(getDurationSeconds());
    syncPlaybackUI(0);
  });

  ws.on("timeupdate", (t) => syncPlaybackUI(t));
  ws.on("seeking", (t) => syncPlaybackUI(t));
  ws.on("play", () => updatePlayButtonUI(true));
  ws.on("pause", () => updatePlayButtonUI(false));
  ws.on("finish", () => updatePlayButtonUI(false));
  ws.on("error", () => activateNativeFallback(resolvedAudioUrl));
}

async function handleExport(fmt) {
  closeAllRowMenus();

  if (editingSegmentId !== null || editingChapterId !== null) {
    showToast(el.transcriptStatus, "Finish or cancel your active inline edit before exporting.", true);
    return;
  }

  if (dirtySegments.size > 0 || chaptersDirty) {
    const saveFirst = window.confirm(
      "You have unsaved edits. Save your changes to SQLite before exporting?"
    );
    if (!saveFirst) return;
    const saved = await saveAllPendingEdits();
    if (!saved) return;
  }

  const resp = await apiFetch(`/api/export/${encodeURIComponent(transcriptId)}/${encodeURIComponent(fmt)}`);
  if (!resp.ok) {
    const errPayload = await resp.json().catch(() => ({}));
    showToast(el.transcriptStatus, errPayload?.error?.message || "Export failed.", true);
    return;
  }

  const warning = resp.headers.get("X-Audixa-Warning");
  const blob = await resp.blob();
  const disp = resp.headers.get("Content-Disposition") || "";
  const match = /filename\*?=(?:UTF-8''|"?)([^";]+)/i.exec(disp);
  const filename = match ? decodeURIComponent(match[1].replace(/"/g, "")) : `audixa.${fmt}`;

  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);

  if (warning) {
    showToast(el.chaptersStatus, `Exported YouTube chapters. Note: ${warning}`);
  } else {
    showToast(el.transcriptStatus, `Exported ${filename}`);
  }
}

async function loadWorkspace() {
  if (!transcriptId) {
    el.loading.classList.add("hidden");
    el.loadError.textContent = "Invalid or missing recording ID.";
    el.loadError.classList.remove("hidden");
    return;
  }
  try {
    await ensureSession().catch(() => {});
    const resp = await apiFetch(`/api/transcript/${encodeURIComponent(transcriptId)}`);
    const payload = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      el.loading.classList.add("hidden");
      el.loadError.textContent = payload?.error?.message || "Could not load transcript.";
      el.loadError.classList.remove("hidden");
      return;
    }

    transcriptData = payload;
    segments = payload.segments || [];
    chapters = payload.chapters || [];

    document.title = `${payload.original_name} — Audixa Editor`;
    el.editorFilename.textContent = payload.original_name;
    el.editorFilename.title = payload.original_name;
    const modeLabel = payload.mode === "song" ? "Song / Lyrics" : "Transcript";
    const langCode = payload.detected_language || payload.requested_language || "auto";
    const langLabel = LANGUAGE_NAMES[langCode] || langCode;
    el.workspaceSubmeta.textContent = `${modeLabel} • ${formatTime(payload.duration)} • ${langLabel}`;
    el.totalTime.textContent = formatTime(payload.duration);

    el.retranscribeLang.value = payload.requested_language || "auto";
    el.retranscribeMode.value = payload.mode || "speech";

    el.loading.classList.add("hidden");
    el.workspace.classList.remove("hidden");

    renderChapters();
    renderSegments();
    updateSaveButtons();
    initPlayer(payload);
  } catch (_err) {
    el.loading.classList.add("hidden");
    el.loadError.textContent = "Failed to connect to transcription server.";
    el.loadError.classList.remove("hidden");
  }
}

// Player & transport controls
el.playPauseBtn.addEventListener("click", togglePlayPause);
el.skipBackBtn.addEventListener("click", () => seekTo(getCurrentTimeSeconds() - 15));
el.skipFwdBtn.addEventListener("click", () => seekTo(getCurrentTimeSeconds() + 15));

el.speedSelect.addEventListener("change", () => {
  const rate = Number(el.speedSelect.value) || 1;
  if (usingNativeFallback) el.nativeAudio.playbackRate = rate;
  else if (ws) ws.setPlaybackRate(rate, true);
});

el.volumeSlider.addEventListener("input", () => {
  const vol = Number(el.volumeSlider.value);
  if (vol > 0) lastVolume = vol;
  if (usingNativeFallback) {
    el.nativeAudio.volume = vol;
    el.nativeAudio.muted = vol === 0;
  } else if (ws) {
    ws.setVolume(vol);
    ws.setMuted(vol === 0);
  }
});

el.muteBtn.addEventListener("click", () => {
  const currentMuted = usingNativeFallback ? el.nativeAudio.muted : ws ? ws.getMuted() : false;
  if (currentMuted) {
    const restore = lastVolume > 0 ? lastVolume : 1;
    el.volumeSlider.value = String(restore);
    if (usingNativeFallback) {
      el.nativeAudio.muted = false;
      el.nativeAudio.volume = restore;
    } else if (ws) {
      ws.setMuted(false);
      ws.setVolume(restore);
    }
  } else {
    el.volumeSlider.value = "0";
    if (usingNativeFallback) el.nativeAudio.muted = true;
    else if (ws) ws.setMuted(true);
  }
});

document.addEventListener("keydown", (e) => {
  const tag = document.activeElement?.tagName?.toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select") return;
  if (e.code === "Space") {
    e.preventDefault();
    togglePlayPause();
  } else if (e.key === "ArrowLeft") {
    e.preventDefault();
    seekTo(getCurrentTimeSeconds() - 5);
  } else if (e.key === "ArrowRight") {
    e.preventDefault();
    seekTo(getCurrentTimeSeconds() + 5);
  }
});

// Chapters interactions
el.addChapterBtn.addEventListener("click", () => {
  el.addChapterForm.classList.remove("hidden");
  el.newChapterTitle.value = "";
  el.newChapterTitle.focus();
});

el.cancelAddChapterBtn.addEventListener("click", () => {
  el.addChapterForm.classList.add("hidden");
});

el.addChapterForm.addEventListener("submit", (e) => {
  e.preventDefault();
  const title = el.newChapterTitle.value.trim();
  if (!title) {
    showToast(el.chaptersStatus, "Please enter a chapter title.", true);
    return;
  }
  const t = Math.round(getCurrentTimeSeconds() * 1000) / 1000;
  const dur = getDurationSeconds();
  if (t >= dur) {
    showToast(el.chaptersStatus, "Cannot add a chapter at or past the end of audio.", true);
    return;
  }
  if (chapters.some((ch) => Math.abs(ch.start - t) < 0.1)) {
    showToast(el.chaptersStatus, "A chapter marker already exists within 0.1 seconds of this time.", true);
    return;
  }

  chapters.push({
    id: crypto.randomUUID(),
    start: t,
    end: dur,
    title: title.slice(0, 100),
  });
  recomputeChapterBounds();
  chaptersDirty = true;
  el.addChapterForm.classList.add("hidden");
  updateSaveButtons();
  showToast(el.chaptersStatus, "Chapter added. Click Save to persist.");
  renderChapters();
});

el.chaptersMenuBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  const wasOpen = !el.chaptersMenu.classList.contains("hidden");
  closeAllRowMenus();
  if (!wasOpen) {
    el.chaptersMenu.classList.remove("hidden");
    el.chaptersMenuBtn.setAttribute("aria-expanded", "true");
  }
});

el.saveChaptersMenuBtn.addEventListener("click", () => {
  closeAllRowMenus();
  saveChapterEdits();
});

el.regenChaptersBtn.addEventListener("click", async () => {
  closeAllRowMenus();
  if (dirtySegments.size > 0) {
    const saveFirst = window.confirm(
      "You have unsaved transcript edits. Save transcript changes before regenerating chapters?"
    );
    if (!saveFirst) return;
    const saved = await saveTranscriptEdits();
    if (!saved) return;
  }

  const msg = chaptersDirty
    ? "Discard unsaved chapter edits and regenerate automatic chapters?"
    : "Replace current chapters with automatically detected chapters from the latest transcript?";
  if (!window.confirm(msg)) return;

  isSaving = true;
  updateSaveButtons();
  try {
    const resp = await apiFetch(`/api/chapters/${encodeURIComponent(transcriptId)}/regenerate`, {
      method: "POST",
    });
    const payload = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      showToast(el.chaptersStatus, payload?.error?.message || "Failed to regenerate chapters.", true);
      return;
    }
    chapters = payload.chapters || [];
    chaptersDirty = false;
    editingChapterId = null;
    showToast(el.chaptersStatus, "Chapters regenerated from latest transcript.");
    renderChapters();
  } finally {
    isSaving = false;
    updateSaveButtons();
  }
});

// Save pill & transcript toolbar
el.saveStatusPill.addEventListener("click", () => {
  if (dirtySegments.size > 0 || chaptersDirty) {
    saveAllPendingEdits();
  }
});

el.saveTranscriptBtn.addEventListener("click", saveTranscriptEdits);

el.copyTranscriptBtn.addEventListener("click", async () => {
  const plainText = segments.map((s) => s.text).join("\n");
  try {
    await navigator.clipboard.writeText(plainText);
    showToast(el.transcriptStatus, "Copied transcript text to clipboard.");
  } catch (_err) {
    showToast(el.transcriptStatus, "Could not access clipboard. Use Export > Plain Text instead.", true);
  }
});

// Search & navigation
el.searchInput.addEventListener("input", () => {
  searchQuery = el.searchInput.value;
  el.clearSearchBtn.classList.toggle("hidden", searchQuery.length === 0);
  renderSegments();
});

el.searchInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && matchElements.length > 0) {
    e.preventDefault();
    focusMatchAt(e.shiftKey ? currentMatchIndex - 1 : currentMatchIndex + 1);
  }
});

el.prevMatchBtn.addEventListener("click", () => {
  if (matchElements.length > 0) focusMatchAt(currentMatchIndex - 1);
});

el.nextMatchBtn.addEventListener("click", () => {
  if (matchElements.length > 0) focusMatchAt(currentMatchIndex + 1);
});

el.clearSearchBtn.addEventListener("click", () => {
  searchQuery = "";
  el.searchInput.value = "";
  el.clearSearchBtn.classList.add("hidden");
  renderSegments();
  el.searchInput.focus();
});

el.followPlaybackToggle.addEventListener("change", () => {
  followPlayback = el.followPlaybackToggle.checked;
});

// Export dropdown
el.exportMenuBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  const wasOpen = !el.exportMenu.classList.contains("hidden");
  closeAllRowMenus();
  if (!wasOpen) {
    el.exportMenu.classList.remove("hidden");
    el.exportMenuBtn.setAttribute("aria-expanded", "true");
  }
});

el.exportMenu.addEventListener("click", (e) => {
  const item = e.target.closest(".export-item");
  if (item) handleExport(item.dataset.fmt);
});

document.addEventListener("click", () => {
  closeAllRowMenus();
});

// Re-transcribe modal
el.openRetranscribeBtn.addEventListener("click", () => {
  el.retranscribeModal.classList.remove("hidden");
});

el.retranscribeConfirmBtn.addEventListener("click", async () => {
  if (hasUnsavedChanges()) {
    const proceed = window.confirm(
      "You have unsaved edits. Re-transcribing will overwrite the current transcript and chapters. Continue?"
    );
    if (!proceed) return;
  }

  el.retranscribeConfirmBtn.disabled = true;
  try {
    const resp = await apiFetch(`/api/retry/${encodeURIComponent(transcriptId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        language: el.retranscribeLang.value,
        mode: el.retranscribeMode.value,
      }),
    });
    const payload = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      el.retranscribeModal.classList.add("hidden");
      showToast(el.transcriptStatus, payload?.error?.message || "Could not start re-transcription.", true);
      return;
    }
    dirtySegments.clear();
    chaptersDirty = false;
    window.location.href = `/?job=${encodeURIComponent(transcriptId)}`;
  } finally {
    el.retranscribeConfirmBtn.disabled = false;
  }
});

// Navigation & unload guards
document.querySelectorAll("#upload-new-link, .js-nav-home, .js-nav-recordings").forEach((link) => {
  link.addEventListener("click", (e) => {
    if (hasUnsavedChanges()) {
      if (!window.confirm("You have unsaved edits. Leave without saving?")) {
        e.preventDefault();
      }
    }
  });
});

window.addEventListener("beforeunload", (e) => {
  if (hasUnsavedChanges()) {
    e.preventDefault();
    e.returnValue = "";
  }
});

loadWorkspace();
