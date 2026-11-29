// Guided setup on its own page, /setup (docs/plans/general_open_guided-first-time-setup.md, I5/I6).
//
// /setup serves the configuration page in setup mode: the steps show the editor's panels one at
// a time (D1: one model and one save path), so Back and Next keep all edits, and the last step
// saves through the editor's own save bar. Nothing is stored in the browser (D7). Without a
// configuration every page leads here and the menu is hidden until the setup is saved; an invalid
// configuration is repaired on /config instead (D2). With a configuration, /setup needs the
// administrator, and /config only offers a small link to it, in admin mode.
//
// First step after the welcome: the administrator password, while none exists. Whoever opens the
// setup first sets it (no setup code; the owner accepted that risk on 2026-11-29).

const SETUP_STEPS = [
  { id: "welcome", label: "Welcome" },
  { id: "password", label: "Administrator" },
  { id: "connection", label: "Connection" },
  { id: "controllers", label: "Controllers" },
  { id: "zones", label: "Zones" },
  { id: "inputs", label: "Inputs" },
  { id: "review", label: "Review and save" },
];

const SETUP_NOTICE = "Changes are saved only when you finish setup. Reloading or closing this page may lose unsaved changes.";

function setupStepText(step, context) {
  const first = Boolean(context.firstSetup);
  switch (step) {
    case "welcome":
      return first ? [
        "This setup creates the configuration of your Russound system: how the Pi reaches the controller, which controllers and zones you have, and which inputs you use.",
        "Have ready: how many controllers there are and how many zones each one has, the names of your rooms and of the sources connected to the inputs.",
        SETUP_NOTICE,
      ] : [
        "Go through the current configuration step by step and change what you need.",
        SETUP_NOTICE,
      ];
    case "password":
      return [
        "Choose the administrator password. It protects the configuration and the updates; everyone else can still use the rooms and playback.",
        "Use at least 12 characters. A shorter one, such as a PIN, is weaker: accept that risk explicitly below.",
      ];
    case "connection":
      return [
        "How the web app reaches the Russound controller: a TCP gateway (address and port) or a serial device.",
        context.managed
          ? "Values marked Environment are set by this installation and need no change here."
          : "Enter the address of the gateway. Saving does not test it; the connection shows on the last step and on the Status page.",
      ];
    case "controllers":
      return ["Enable each controller of your system and choose how many zones it has."];
    case "zones":
      return [
        "Enable the zones you use and give each one the name of its room. Zones you hide stay controllable but do not show on the Rooms page.",
      ];
    case "inputs":
      return context.outputs > 0 ? [
        "Enable the inputs you use and name the source on each one.",
        "If an input is wired to one of the Pi's playback outputs, choose that output as its stream mapping; the input then shows the station that is playing. The mapping states your wiring, it is not tested.",
      ] : [
        "Enable the inputs you use and name the source on each one.",
        "No playback outputs are known yet, so leave the stream mapping on Not mapped; you can map inputs later.",
      ];
    case "review":
      return ["Check the summary. Save stores the configuration; it does not switch anything on."];
    case "done":
      return [
        "The configuration is saved. Below is what the Pi has observed since then; it updates by itself.",
        "Reported readiness does not prove that sound is audible: play a source in a room to check.",
      ];
    default:
      return [];
  }
}

// Checks only the values of one step (the server validates the whole configuration on save).
function validateSetupStep(step, model) {
  if (step === "password") {
    const { first = "", second = "", allowShort = false } = model.password || {};
    const minimum = allowShort ? 4 : 12;
    if (first.length < minimum || first.length > 256) {
      return allowShort ? "Use at least 4 characters." : "Use at least 12 characters, or accept a short password below.";
    }
    if (first !== second) return "The two passwords differ.";
  }
  if (step === "connection") {
    const fields = model.fields;
    if (fields.mode === "serial") {
      if (!fields.device.trim()) return "Enter the serial device, for example /dev/ttyUSB0.";
      if (!Number.isInteger(fields.baud) || fields.baud < 1 || fields.baud > 4000000) return "Enter a baud rate from 1 to 4000000.";
    } else {
      if (!fields.host.trim()) return "Enter the address of the gateway.";
      if (!Number.isInteger(fields.port) || fields.port < 1 || fields.port > 65535) return "Enter a TCP port from 1 to 65535.";
    }
    if (!Number.isFinite(fields.poll) || fields.poll < 1) return "Enter a poll interval of at least 1 second.";
  }
  if (step === "controllers" && !model.controllers.length) return "Enable at least one controller.";
  if (step === "zones") {
    const enabled = model.zones.filter((zone) => zone.enabled);
    if (!enabled.length) return "Enable at least one zone.";
    const unnamed = enabled.find((zone) => !zone.name.trim());
    if (unnamed) return `Name zone ${unnamed.zone} of controller ${unnamed.controller}.`;
  }
  if (step === "inputs") {
    const enabled = model.sources.filter((source) => source.enabled);
    if (!enabled.length) return "Enable at least one input.";
    const unnamed = enabled.find((source) => !source.name.trim());
    if (unnamed) return `Name input ${unnamed.id}.`;
  }
  return "";
}

function outputLabel(binding, outputs) {
  if (!binding) return "not mapped";
  const output = (outputs || []).find((item) => item.agent_id === binding.agent_id && item.output_id === binding.output_id);
  return `playback output ${binding.output_id}${output ? "" : " (unavailable)"}`;
}

// The review: what will be saved and, for an existing configuration, what it changes.
function setupReview(model, baseline) {
  const fields = model.fields;
  const sections = [];
  const connection = fields.mode === "serial"
    ? `Serial device ${fields.device} at ${fields.baud} baud`
    : `TCP gateway ${fields.host}:${fields.port}`;
  sections.push({ title: "Connection", lines: [connection, `Status read every ${fields.poll} s`] });
  sections.push({
    title: "Controllers",
    lines: model.controllers.map((controller) => `Controller ${controller.id}: ${controller.zone_count} zones`),
  });
  const zones = model.zones.filter((zone) => zone.enabled);
  sections.push({
    title: `Zones (${zones.length})`,
    lines: zones.map((zone) => `${zone.name} (controller ${zone.controller}, zone ${zone.zone})${zone.visible ? "" : ", hidden on the Rooms page"}`),
  });
  const sources = model.sources.filter((source) => source.enabled);
  sections.push({
    title: `Inputs (${sources.length})`,
    lines: sources.map((source) => `${source.name} (input ${source.id}), ${outputLabel(source.playback_output, model.outputs)}`),
  });

  const impact = [];
  if (baseline.firstSetup) {
    impact.push("Creates the configuration. The web app then connects to the controller and reads the zones' status.");
  } else {
    const before = baseline.fields;
    if (before && (before.mode !== fields.mode || before.host !== fields.host || before.port !== fields.port ||
        before.device !== fields.device || before.baud !== fields.baud)) {
      impact.push("The connection changes: the web app reconnects to the controller.");
    }
    const enabledNow = new Set(zones.map((zone) => `${zone.controller}/${zone.zone}`));
    const removedZones = (baseline.zones || []).filter((zone) => zone.enabled && !enabledNow.has(`${zone.controller}/${zone.zone}`));
    if (removedZones.length) impact.push(`Zones no longer enabled: ${removedZones.map((zone) => zone.name).join(", ")}.`);
    const sourcesNow = new Set(sources.map((source) => source.id));
    const removedSources = (baseline.sources || []).filter((source) => source.enabled && !sourcesNow.has(source.id));
    if (removedSources.length) impact.push(`Inputs no longer enabled: ${removedSources.map((source) => source.name).join(", ")}.`);
    for (const shortcut of model.shortcuts || []) {
      const lost = (shortcut.zone_addresses || []).some((address) => !enabledNow.has(`${address.controller}/${address.zone}`));
      if (lost || (shortcut.source && !sourcesNow.has(shortcut.source))) {
        impact.push(`Shortcut "${shortcut.name || shortcut.id}" refers to a zone or input that is no longer enabled.`);
      }
    }
    if (!impact.length && !model.dirty) impact.push("No changes: the saved configuration stays as it is.");
  }
  return { sections, impact };
}

// Results after saving (I6): saved, gateway reachable, controller responding, playback agent and
// audio readiness, each from the Status page's cached observations (/api/status/overview) with
// its age. Only an observation made after the save counts; unknown, stale or skipped is no pass.
const RESULT_STATES = { pass: "OK", fail: "Problem", pending: "Waiting", unknown: "Not known", skipped: "Skipped" };

function secondsBetween(earlier, later) {
  return Math.max(0, Math.round((later - earlier) / 1000));
}

function ageText(seconds) {
  return seconds < 4 ? "just now" : seconds < 120 ? `${seconds} s ago` : `${Math.floor(seconds / 60)} min ago`;
}

function setupResults(overview, savedAt) {
  const now = Date.parse(overview?.generated_at || "");
  const results = [{ id: "saved", label: "Configuration saved", state: "pass",
    detail: Number.isFinite(now) && Number.isFinite(savedAt) ? `Saved ${ageText(secondsBetween(savedAt, now))}` : "Saved" }];
  if (!overview || !Array.isArray(overview.sections) || !Number.isFinite(now)) {
    for (const [id, label] of [["gateway", "Gateway reachable"], ["controller", "Controller responding"],
      ["agent", "Playback agent"], ["audio", "Audio readiness"]]) {
      results.push({ id, label, state: "unknown", detail: "The status of the Pi is not available right now." });
    }
    return results;
  }
  const section = (prefix) => overview.sections.find((item) => item.id === prefix || item.id.startsWith(`${prefix}:`));
  const gateway = section("gateway")?.facts || {};
  const observed = Date.parse(gateway.observed_at || "");
  // Seconds precision on both sides: an observation in the save's own second may predate it.
  const fresh = Number.isFinite(observed) && Number.isFinite(savedAt) && observed > Math.floor(savedAt / 1000) * 1000;
  const checked = fresh ? ` (checked ${ageText(secondsBetween(observed, now))})` : "";
  if (!fresh || !["responding", "silent", "unreachable"].includes(gateway.link)) {
    const waiting = "Waiting for the first check after saving.";
    results.push({ id: "gateway", label: "Gateway reachable", state: "pending", detail: waiting });
    results.push({ id: "controller", label: "Controller responding", state: "pending", detail: waiting });
  } else if (gateway.link === "unreachable") {
    results.push({ id: "gateway", label: "Gateway reachable", state: "fail", detail: `The gateway does not accept the connection${checked}.` });
    results.push({ id: "controller", label: "Controller responding", state: "unknown", detail: "Cannot be checked while the gateway is unreachable." });
  } else {
    results.push({ id: "gateway", label: "Gateway reachable", state: "pass", detail: `Connected${checked}.` });
    results.push(gateway.link === "responding"
      ? { id: "controller", label: "Controller responding", state: "pass", detail: `The controller answers the status reads${checked}.` }
      : { id: "controller", label: "Controller responding", state: "fail", detail: `The gateway is reachable, but the controller does not answer${checked}. Check its power and the serial cable.` });
  }
  const agent = section("agent")?.facts || {};
  const audio = section("audio")?.facts || {};
  if (agent.status === "not_configured") {
    const skipped = "No playback agent is configured on this installation.";
    results.push({ id: "agent", label: "Playback agent", state: "skipped", detail: skipped });
    results.push({ id: "audio", label: "Audio readiness", state: "skipped", detail: skipped });
    return results;
  }
  const reported = Date.parse(agent.last_success_at || "");
  const lastReport = Number.isFinite(reported) ? ` (last report ${ageText(secondsBetween(reported, now))})` : "";
  if (agent.status === "ok" && agent.stale) {
    results.push({ id: "agent", label: "Playback agent", state: "unknown", detail: `Connected, but its playback data is stale${lastReport}.` });
  } else if (agent.status === "ok") {
    results.push({ id: "agent", label: "Playback agent", state: "pass", detail: `Connected${lastReport}.` });
  } else if (agent.status === "unavailable") {
    results.push({ id: "agent", label: "Playback agent", state: "fail", detail: `Unreachable${lastReport}. See the Status page.` });
  } else {
    results.push({ id: "agent", label: "Playback agent", state: "unknown", detail: "Not reported." });
  }
  if (agent.status !== "ok") {
    results.push({ id: "audio", label: "Audio readiness", state: "unknown", detail: "Not reported while the playback agent is unavailable." });
  } else if (!audio.reported) {
    results.push({ id: "audio", label: "Audio readiness", state: "unknown", detail: "The agent has not reported its audio hardware." });
  } else if (audio.level === "ok") {
    results.push({ id: "audio", label: "Audio readiness", state: "pass", detail: `Sound card and ${audio.outputs} outputs reported ready.` });
  } else {
    results.push({ id: "audio", label: "Audio readiness", state: "fail", detail: "The agent reports audio problems; see the Status page." });
  }
  return results;
}

if (typeof module !== "undefined") {
  module.exports = { SETUP_STEPS, RESULT_STATES, setupStepText, validateSetupStep, setupReview, setupResults };
}

if (typeof document !== "undefined" && document.getElementById("setupGuide")) {
  const setupPage = window.location.pathname === "/setup";
  const guide = document.getElementById("setupGuide");
  const stepList = document.getElementById("setupSteps");
  const heading = document.getElementById("setupHeading");
  const text = document.getElementById("setupText");
  const error = document.getElementById("setupError");
  const review = document.getElementById("setupReview");
  const passwordForm = document.getElementById("setupPassword");
  const back = document.getElementById("setupBack");
  const next = document.getElementById("setupNext");
  const leave = document.getElementById("setupLeave");
  const again = document.getElementById("setupAgain");
  const resultList = document.getElementById("setupResults");
  const RESULT_POLL_MS = 5000;
  let resultTimer = null;
  let savedAt = null;       // the save in the Pi's clock (from the first overview after it)
  let savedClientAt = null;
  let step = null;
  let opened = false;
  let loginOffered = false;
  let busy = false;
  let baseline = null;      // the saved configuration when the setup started

  const adminState = () => (typeof window.adminModeState === "function" ? window.adminModeState() : null);
  const passwordFields = () => ({
    first: document.getElementById("setupPasswordFirst").value,
    second: document.getElementById("setupPasswordSecond").value,
    allowShort: document.getElementById("setupPasswordShort").checked,
  });

  const model = () => ({
    fields: {
      mode: backendMode.value, host: backendHost.value, port: Number(backendPort.value),
      device: backendDevice.value, baud: Number(backendBaud.value), poll: Number(backendPollInterval.value),
    },
    controllers: collectControllers(),
    zones: collectZoneSlots(),
    sources: collectSourceSlots(),
    shortcuts: collectShortcuts(),
    outputs: configPayload?.playback_outputs || [],
    dirty: hasUnsavedChanges,
    password: passwordFields(),
  });

  const context = () => ({
    firstSetup: Boolean(baseline?.firstSetup ?? configPayload?.config_required),
    managed: [configPayload?.effective_backend?.host?.source, configPayload?.effective_backend?.port?.source,
      configPayload?.effective_backend?.mode?.source].includes("environment"),
    outputs: (configPayload?.playback_outputs || []).length,
  });

  function paragraphs(container, lines) {
    container.replaceChildren(...lines.map((line) => {
      const paragraph = document.createElement("p");
      paragraph.textContent = line;
      if (line === SETUP_NOTICE) paragraph.className = "setup-notice";
      return paragraph;
    }));
  }

  function renderReview() {
    const { sections, impact } = setupReview(model(), baseline || {});
    const nodes = [];
    for (const section of sections) {
      const group = document.createElement("section");
      group.className = "setup-review-group";
      const title = document.createElement("h3");
      title.textContent = section.title;
      const list = document.createElement("ul");
      for (const line of section.lines) {
        const item = document.createElement("li");
        item.textContent = line;
        list.appendChild(item);
      }
      group.append(title, list);
      nodes.push(group);
    }
    const impactList = document.createElement("ul");
    impactList.className = "setup-impact";
    for (const line of impact) {
      const item = document.createElement("li");
      item.textContent = line;
      impactList.appendChild(item);
    }
    nodes.push(impactList);
    review.replaceChildren(...nodes);
  }

  function renderResults(results) {
    resultList.replaceChildren(...results.map((result) => {
      const item = document.createElement("li");
      item.className = "setup-result";
      item.dataset.state = result.state;
      const badge = document.createElement("span");
      badge.className = "setup-result-state";
      badge.textContent = RESULT_STATES[result.state];
      const label = document.createElement("strong");
      label.textContent = result.label;
      const detail = document.createElement("span");
      detail.className = "setup-result-detail";
      detail.textContent = result.detail;
      item.append(badge, label, detail);
      return item;
    }));
  }

  // One poll while the results show, at the configuration page's own pace; stopped when closed.
  async function pollResults() {
    window.clearTimeout(resultTimer);
    if (step !== "done") return;
    let overview = null;
    try {
      const response = await apiFetch("/api/status/overview");
      if (response.ok) overview = await response.json();
    } catch {
      overview = null;
    }
    if (step !== "done") return;
    const serverNow = Date.parse(overview?.generated_at || "");
    if (savedAt === null && Number.isFinite(serverNow)) {
      savedAt = savedClientAt + (serverNow - Date.now());  // the save in the Pi's clock
    }
    renderResults(setupResults(overview, savedAt ?? NaN));
    resultTimer = window.setTimeout(pollResults, RESULT_POLL_MS);
  }

  function showError(problem) {
    error.textContent = problem;
    error.hidden = !problem;
    if (problem) error.focus?.();
  }

  function render(focus = true) {
    guide.hidden = false;
    document.body.dataset.setupStep = step;
    const index = SETUP_STEPS.findIndex((item) => item.id === step);
    const passwordDone = adminState()?.configured === true;
    stepList.replaceChildren(...SETUP_STEPS.map((item, position) => {
      const entryItem = document.createElement("li");
      entryItem.textContent = item.label;
      if (position < index || step === "done" || (item.id === "password" && passwordDone)) entryItem.className = "is-done";
      if (item.id === step) entryItem.setAttribute("aria-current", "step");
      return entryItem;
    }));
    const label = step === "done" ? "Setup saved" : SETUP_STEPS[index].label;
    heading.textContent = step === "done" ? label : `Step ${index + 1} of ${SETUP_STEPS.length}: ${label}`;
    paragraphs(text, setupStepText(step, context()));
    showError("");
    review.hidden = step !== "review";
    resultList.hidden = step !== "done";
    passwordForm.hidden = step !== "password";
    if (step === "review") renderReview();
    back.hidden = index <= 0 || (index === 2 && passwordDone);  // never back into a password already set
    next.hidden = step === "review";
    next.disabled = busy;
    next.textContent = step === "done" ? "Close" : step === "welcome" ? "Start" : step === "password" ? "Set password" : "Next";
    // No way out before the first setup is saved; with a configuration, Cancel returns to /config.
    leave.hidden = step === "done" || !baseline || baseline.firstSetup;
    // The panel of this step is opened, so its fields show without another click.
    const panel = document.querySelector(`[data-setup-panel="${step}"]`);
    if (panel && panel.tagName === "DETAILS") panel.open = true;
    if (step === "zones") document.querySelectorAll("#controllerZones details").forEach((card) => { card.open = true; });
    if (focus) heading.focus();
    window.scrollTo?.({ top: 0 });
  }

  function open() {
    baseline = {
      firstSetup: Boolean(configPayload?.config_required),
      fields: model().fields,
      zones: configPayload?.zone_slots || [],
      sources: configPayload?.source_slots || [],
    };
    step = "welcome";
    render();
  }

  function goTo(index) {
    let target = SETUP_STEPS[Math.min(Math.max(index, 0), SETUP_STEPS.length - 1)].id;
    if (target === "password" && adminState()?.configured) {
      target = index > SETUP_STEPS.findIndex((item) => item.id === step) ? "connection" : "welcome";
    }
    step = target;
    render();
  }

  async function setPassword() {
    const fields = passwordFields();
    busy = true;
    next.disabled = true;
    try {
      const response = await apiFetch("/api/admin/initial-password", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password: fields.first, allow_short: fields.allowShort }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        showError(body?.error?.message || "The password could not be set.");
        if (body?.error?.code === "configured" && typeof window.adminLogin === "function") {
          window.adminLogin({ reason: "Continue the setup", onSuccess: () => goTo(2) });
        }
        return false;
      }
      for (const id of ["setupPasswordFirst", "setupPasswordSecond"]) document.getElementById(id).value = "";
      // admin.js reloads the session (signed in now) and unlocks the editor.
      document.dispatchEvent(new CustomEvent("admin-session-changed", { detail: { source: "setup" } }));
      return true;
    } catch {
      showError("The password could not be set. Check the connection and retry.");
      return false;
    } finally {
      busy = false;
      next.disabled = false;
    }
  }

  async function move(offset) {
    const index = SETUP_STEPS.findIndex((item) => item.id === step);
    if (offset > 0) {
      const problem = validateSetupStep(step, model());
      if (problem) {
        showError(problem);
        return;
      }
      if (step === "password" && !(await setPassword())) return;
    }
    goTo(index + offset);
  }

  if (setupPage) {
    document.body.classList.add("setup-page");
    next.addEventListener("click", () => {
      if (step === "done") {
        window.clearTimeout(resultTimer);
        window.location.assign(baseline?.firstSetup ? "/" : "/config");
        return;
      }
      move(1);
    });
    back.addEventListener("click", () => move(-1));
    leave.addEventListener("click", () => window.location.assign("/config"));
    passwordForm.addEventListener("submit", (event) => { event.preventDefault(); move(1); });

    document.addEventListener("config-loaded", () => {
      const state = configPayload?.configuration?.load_state;
      if (state !== "missing" && state !== "valid") {
        window.location.replace("/config");  // an invalid or unreadable file: repair guidance there (D2)
        return;
      }
      if (!opened) {
        opened = true;
        open();
      } else if (step !== null) {
        render(false);
      }
    });
    // With a configuration the setup is an administrator action: offer the login once.
    document.addEventListener("admin-mode-changed", () => {
      const state = adminState();
      if (step !== null) render(false);
      if (!loginOffered && state?.known && state.configured && !state.elevated &&
          configPayload && !configPayload.config_required && typeof window.adminLogin === "function") {
        loginOffered = true;
        window.adminLogin({ reason: "Run the guided setup" });
      }
    });
    document.addEventListener("config-saved", () => {
      step = "done";
      savedClientAt = Date.now();
      savedAt = null;
      renderResults(setupResults(null, NaN).slice(0, 1));
      render();
      pollResults();
    });
    // Edits on the review step (e.g. after a failed save) update the summary.
    document.addEventListener("input", () => { if (step === "review") renderReview(); });
    document.addEventListener("change", () => { if (step === "review") renderReview(); });
  } else {
    // /config: without a configuration the setup page takes over; with one, a small link that
    // only the administrator sees (in admin mode, or where no password exists, so no lock either).
    const updateAgain = () => {
      const state = adminState();
      const admin = Boolean(state?.known && (state.elevated || !state.configured));
      again.hidden = !admin || configPayload?.configuration?.load_state !== "valid" ||
        configPayload.config_writable === false;
    };
    document.addEventListener("config-loaded", () => {
      if (configPayload?.configuration?.load_state === "missing" && configPayload.config_writable !== false) {
        window.location.replace("/setup");
        return;
      }
      updateAgain();
    });
    document.addEventListener("admin-mode-changed", updateAgain);
  }
}
