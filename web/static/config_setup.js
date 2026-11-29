// Guided setup on the configuration page (docs/plans/general_open_guided-first-time-setup.md, I5).
//
// The steps show the existing editor panels one at a time (D1: one model and one save path):
// every value lives in those panels, so Back, Next and "Show all settings" keep all edits, and
// the last step saves through the editor's own save bar. Nothing is stored in the browser (D7).
// A missing configuration opens the setup by itself; an invalid one does not (D2).

const SETUP_STEPS = [
  { id: "welcome", label: "Welcome" },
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
      return ["The configuration is saved. The Rooms page now shows your zones; the Status page shows the controller connection."];
    default:
      return [];
  }
}

// Checks only the values of one step (the server validates the whole configuration on save).
function validateSetupStep(step, model) {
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

if (typeof module !== "undefined") {
  module.exports = { SETUP_STEPS, setupStepText, validateSetupStep, setupReview };
}

if (typeof document !== "undefined" && document.getElementById("setupGuide")) {
  const guide = document.getElementById("setupGuide");
  const stepList = document.getElementById("setupSteps");
  const heading = document.getElementById("setupHeading");
  const text = document.getElementById("setupText");
  const error = document.getElementById("setupError");
  const review = document.getElementById("setupReview");
  const back = document.getElementById("setupBack");
  const next = document.getElementById("setupNext");
  const leave = document.getElementById("setupLeave");
  const entry = document.getElementById("setupEntry");
  const start = document.getElementById("setupStart");
  let step = null;          // null: the full editor
  let opened = false;       // the setup opened by itself once per page load
  let baseline = null;      // the saved configuration when the setup started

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
  });

  const context = () => ({
    firstSetup: Boolean(configPayload?.config_required),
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

  function render(focus = true) {
    const active = step !== null;
    guide.hidden = !active;
    if (active) document.body.dataset.setupStep = step;
    else delete document.body.dataset.setupStep;
    const writable = Boolean(configPayload) && configPayload.config_writable !== false;
    const valid = configPayload?.configuration?.load_state === "valid";
    entry.hidden = active || !valid || !writable;
    if (!active) return;

    const index = SETUP_STEPS.findIndex((item) => item.id === step);
    stepList.replaceChildren(...SETUP_STEPS.map((item, position) => {
      const entryItem = document.createElement("li");
      entryItem.textContent = item.label;
      if (position < index || step === "done") entryItem.className = "is-done";
      if (item.id === step) entryItem.setAttribute("aria-current", "step");
      return entryItem;
    }));
    const label = step === "done" ? "Setup saved" : SETUP_STEPS[index].label;
    heading.textContent = step === "done" ? label : `Step ${index + 1} of ${SETUP_STEPS.length}: ${label}`;
    paragraphs(text, setupStepText(step, context()));
    error.hidden = true;
    review.hidden = step !== "review";
    if (step === "review") renderReview();
    back.hidden = index <= 0;
    next.hidden = step === "review";
    next.textContent = step === "done" ? "Close" : step === "welcome" ? "Start" : "Next";
    leave.hidden = step === "done";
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

  function move(offset) {
    const index = SETUP_STEPS.findIndex((item) => item.id === step);
    if (offset > 0) {
      const problem = validateSetupStep(step, model());
      if (problem) {
        error.textContent = problem;
        error.hidden = false;
        error.focus?.();
        return;
      }
    }
    step = SETUP_STEPS[Math.min(Math.max(index + offset, 0), SETUP_STEPS.length - 1)].id;
    render();
  }

  next.addEventListener("click", () => {
    if (step === "done") {
      step = null;
      render(false);
      return;
    }
    move(1);
  });
  back.addEventListener("click", () => move(-1));
  // The full editor shows the same values: nothing is lost or saved by leaving.
  leave.addEventListener("click", () => { step = null; render(false); });
  start.addEventListener("click", open);

  document.addEventListener("config-loaded", () => {
    // Only a missing configuration starts the setup (never an invalid or unreadable one).
    if (!opened && configPayload?.config_required && configPayload?.configuration?.load_state === "missing" &&
        configPayload.config_writable !== false) {
      opened = true;
      open();
      return;
    }
    render(false);
  });
  document.addEventListener("config-saved", () => {
    if (step !== null) {
      step = "done";
      render();
    } else {
      render(false);
    }
  });
  // Edits on the review step (e.g. after a failed save) update the summary.
  document.addEventListener("input", () => { if (step === "review") renderReview(); });
  document.addEventListener("change", () => { if (step === "review") renderReview(); });
}
