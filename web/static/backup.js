// "Backup and restore" on the System page (docs/plans/general_open_backup-and-restore.md).
//
// Shown in admin mode only, like "Pi system". Downloading a backup happens here; restoring
// (from a file or as "Undo the last restore") runs on /setup, the guided setup, so there is
// one restore workflow with its checks, summary and save.

function backupDate(value) {
  const date = new Date(value || "");
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

// What the panel shows for a GET /api/admin/backup/status answer.
function backupPanelView(status) {
  if (!status) return { pill: ["Checking…", "unknown"], lines: [], download: false, safety: null };
  if (!status.available) {
    return { pill: ["Not set up", "unknown"], download: false, safety: null,
      lines: ["There is nothing to back up until the setup is saved."] };
  }
  const when = backupDate(status.last_download_at);
  const lines = [when ? `Last backup downloaded: ${when}.` : "No backup has been downloaded from this Pi yet."];
  if (when && status.changed_since_download) lines.push("The configuration changed since then: download a new backup.");
  const pill = !when ? ["No backup", "warning"] : status.changed_since_download ? ["Back up again", "warning"] : ["Backed up", "ok"];
  const copy = status.safety_copy;
  const safety = copy ? {
    valid: copy.valid !== false,
    text: copy.valid === false
      ? "The safety copy from the last restore is damaged and cannot be used."
      : `Before the last restore (${backupDate(copy.created_at) || "date unknown"}), the Pi kept a copy of the state before it.`,
  } : null;
  return { pill, lines, download: true, safety };
}

if (typeof module !== "undefined") {
  module.exports = { backupPanelView, backupDate };
}

if (typeof document !== "undefined" && document.getElementById("backupPanel")) {
  const panel = document.getElementById("backupPanel");
  const pill = document.getElementById("backupState");
  const info = document.getElementById("backupInfo");
  const message = document.getElementById("backupMessage");
  const download = document.getElementById("backupDownload");
  const restore = document.getElementById("backupRestore");
  const safetyBox = document.getElementById("backupSafety");
  const safetyText = document.getElementById("backupSafetyText");
  const undo = document.getElementById("backupUndo");
  const safetyDownload = document.getElementById("backupSafetyDownload");
  let status = null;

  const elevated = () => {
    const state = typeof window.adminModeState === "function" ? window.adminModeState() : null;
    return Boolean(state?.known && state.configured && state.elevated);
  };

  // Administrator routes check the CSRF token on every request, reads included.
  const adminHeaders = () => {
    const token = typeof window.adminCsrfToken === "function" ? window.adminCsrfToken() : null;
    return token ? { "X-CSRF-Token": token } : {};
  };

  function showMessage(text) {
    message.textContent = text || "";
    message.hidden = !text;
  }

  function render() {
    panel.hidden = !elevated();
    if (panel.hidden) return;
    const view = backupPanelView(status);
    pill.textContent = view.pill[0];
    pill.className = `status-pill host-level host-level-${view.pill[1]}`;
    info.replaceChildren(...view.lines.map((line) => Object.assign(document.createElement("p"), {
      className: "status-meta", textContent: line })));
    download.hidden = !view.download;
    restore.hidden = false;
    safetyBox.hidden = !view.safety;
    if (view.safety) {
      safetyText.textContent = view.safety.text;
      undo.hidden = !view.safety.valid;
    }
  }

  async function refresh() {
    if (!elevated()) {
      status = null;
      render();
      return;
    }
    try {
      const response = await apiFetch("/api/admin/backup/status", { headers: adminHeaders() });
      status = response.ok ? await response.json() : null;
    } catch {
      status = null;
    }
    render();
  }

  // The browser saves the file under the name the Pi gives it.
  async function save(path, fallbackName) {
    showMessage("");
    try {
      const response = await apiFetch(path, { timeoutMs: 30000, headers: adminHeaders() });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        showMessage(body?.error?.message || `The backup could not be downloaded (${response.status}).`);
        return false;
      }
      const blob = await response.blob();
      const disposition = response.headers.get("Content-Disposition") || "";
      const name = /filename="([^"]+)"/.exec(disposition)?.[1] || fallbackName;
      const link = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: name });
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 10000);
      return true;
    } catch {
      showMessage("The backup could not be downloaded. Check the connection and try again.");
      return false;
    }
  }

  download.addEventListener("click", async () => {
    download.disabled = true;
    if (await save("/api/admin/backup", "musicpi.musicpi-backup")) await refresh();
    download.disabled = false;
  });
  safetyDownload.addEventListener("click", () => save("/api/admin/backup/safety-copy", "before-restore.musicpi-backup"));
  restore.addEventListener("click", () => window.location.assign("/setup?restore=file"));
  undo.addEventListener("click", () => window.location.assign("/setup?restore=undo"));

  document.addEventListener("admin-mode-changed", refresh);
  refresh();
}
