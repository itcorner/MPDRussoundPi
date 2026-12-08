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

// Shutting the Pi down before it is set up (decided 2026-12-02): otherwise only SSH could.
const SETUP_SHUTDOWN_TEXT = {
  confirm: "Shut the Pi down? Playback and this page stop. The Pi stays off until its power is unplugged and "
    + "plugged in again; the setup continues where it was saved.",
  done: "The Pi is shutting down. Wait until the green light on the Pi has stopped flickering (about 20 seconds), "
    + "then unplug the power.",
};

// Before the first configuration exists the setup offers the shutdown. Without a password anyone may
// use it; once a password exists only the administrator, so a guest signs in first (the server
// checks the same).
function setupShutdownNeedsLogin(adminState) {
  return Boolean(adminState && adminState.configured && !adminState.elevated);
}

const SETUP_STEPS = [
  { id: "welcome", label: "Welcome" },
  { id: "password", label: "Administrator" },
  { id: "connection", label: "Connection" },
  { id: "controllers", label: "Controllers" },
  { id: "zones", label: "Zones" },
  { id: "inputs", label: "Inputs" },
  { id: "stations", label: "Radio stations" },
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
        "Replacing a Pi or its SD card? Choose Restore from a backup to bring back the installation from a backup file.",
        SETUP_NOTICE,
      ] : [
        "Go through the current configuration step by step and change what you need, or restore the whole configuration from a backup file.",
        SETUP_NOTICE,
      ];
    case "restore-file":
      return context.undo ? [
        "Checking the safety copy the Pi kept before the last restore…",
        "Nothing changes until you save on the last step.",
      ] : [
        "Choose the backup file (.musicpi-backup) you downloaded from the System page.",
        "The Pi checks the whole file first. Nothing changes until you save on the last step.",
      ];
    case "restore-summary":
      return first ? [
        "This is what the backup contains. Next shows everything filled in for a last check; Back on that step walks through the settings, for example to change the connection for new hardware.",
      ] : [
        "This is what the backup contains and what it changes. Next shows everything filled in for a last check.",
        "Before saving, the Pi keeps a copy of the current state, so the restore can be undone on the System page.",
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
          : "Enter the address of the gateway. Saving does not test it; the connection shows on the last step and on the System page.",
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
    case "stations":
      return context.playbackOutputs > 0 ? [
        "Choose the radio station each playback output starts with, from the favorites or a TuneIn search. Nothing plays until you choose.",
        "The stations start when you save the setup. You can skip this and choose them later on the Playback page.",
      ] : context.playbackUnreachable ? [
        "The playback outputs cannot be reached right now; trying again every few seconds.",
        "You can also skip this and choose the stations later on the Playback page.",
      ] : [
        "No playback outputs are connected yet, so there is nothing to choose. Stations are chosen later on the Playback page.",
      ];
    case "review":
      return context.restore ? [
        "Check the summary. Saving restores this configuration, then starts the radio stations from the backup.",
      ] : ["Check the summary. Save stores the configuration; it does not switch anything on."];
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
// ---------------------------------------------------------------- radio stations (first start)

// The outputs the setup can start a station on: per agent that allows choosing a favorite.
function stationOutputs(playback) {
  const outputs = [];
  for (const agent of playback?.agents || []) {
    const snapshot = agent.snapshot;
    if (agent.status !== "ok" || !snapshot || !(agent.write_operations || []).includes("select_favorite")) continue;
    for (const output of snapshot.outputs || []) {
      const selection = output.selection || {};
      outputs.push({
        agent_id: agent.agent_id, output_id: output.id, label: output.label || output.id,
        current: selection.key || selection.station_id ? { key: selection.key, name: selection.station_name || selection.label || selection.key } : null,
        tunein: (agent.write_operations || []).includes("set_tunein_station"),
      });
    }
  }
  return outputs;
}

// Whether outputs may still appear: the playback state could not be read, or an agent is
// configured but not reachable at the moment (rc.2 acceptance, 2026-12-02: one failed poll as the
// step opened showed "No playback outputs" for good). The step then asks again.
function stationsUnreachable(playback) {
  if (!playback) return true;
  return (playback.agents || []).some((agent) => agent.status !== "ok" || !agent.snapshot);
}

function stationFavorites(playback, agentId) {
  const agent = (playback?.agents || []).find((item) => item.agent_id === agentId);
  return (agent?.snapshot?.favorites?.stations || []).map((item) => ({ key: item.key, name: item.name || item.key }));
}

// The operation that makes ``output`` play ``choice`` (null when nothing changes), with the revisions
// of the current snapshot. Choices: keep, none (stop), favorite {key}, tunein {id, name}.
function stationOperation(playback, output, choice, key) {
  const agent = (playback?.agents || []).find((item) => item.agent_id === output.agent_id);
  const current = (agent?.snapshot?.outputs || []).find((item) => item.id === output.output_id);
  if (!agent?.snapshot || !current || !choice || choice.kind === "keep") return null;
  if (choice.kind === "none" && !output.current) return null;
  if (choice.kind === "favorite" && output.current?.key === choice.key) return null;
  const body = { action: { none: "stop", favorite: "select_favorite", tunein: "set_tunein_station" }[choice.kind],
    expected_config_revision: agent.snapshot.config_revision, expected_control_revision: current.control_revision,
    idempotency_key: key };
  if (!body.action) return null;
  if (choice.kind === "favorite") body.key = choice.key;
  if (choice.kind === "tunein") Object.assign(body, { station_id: choice.id, station_name: choice.name });
  return { path: `/api/playback/agents/${encodeURIComponent(output.agent_id)}/outputs/${encodeURIComponent(output.output_id)}/operations`, body };
}

// The output's current control revision in a /api/playback snapshot (null when unknown). The agent
// moves it on with every applied operation, for all outputs: the next operation needs the new one.
function controlRevision(playback, output) {
  const agent = (playback?.agents || []).find((item) => item.agent_id === output.agent_id);
  return (agent?.snapshot?.outputs || []).find((item) => item.id === output.output_id)?.control_revision || null;
}

function choiceText(output, choice) {
  if (!choice || choice.kind === "keep") return output.current ? `keeps ${output.current.name}` : "no station";
  if (choice.kind === "none") return output.current ? `stops ${output.current.name}` : "no station";
  return choice.name;
}

function stationReviewLines(stations) {
  if (!stations || !stations.outputs.length) return ["No playback outputs: nothing to choose."];
  if (stations.skipped) return ["Skipped: choose them later on the Playback page."];
  return stations.outputs.map((output) => `${output.label}: ${choiceText(output, stations.choices[`${output.agent_id}/${output.output_id}`])}`);
}

// The result row of the stations: states of the operations sent after saving.
function stationResult(stations, outcomes) {
  const label = "Radio stations";
  if (!stations || !stations.outputs.length) return { id: "stations", label, state: "skipped", detail: "No playback outputs are connected." };
  if (stations.skipped) return { id: "stations", label, state: "skipped", detail: "Skipped: choose them on the Playback page." };
  const sent = Object.entries(outcomes || {});
  if (!sent.length) return { id: "stations", label, state: "skipped", detail: "Nothing to change." };
  const failed = sent.filter(([, item]) => ["failed", "expired", "superseded", "outcome_unknown", "error"].includes(item.status));
  if (failed.length) {
    return { id: "stations", label, state: "fail",
      detail: failed.map(([, item]) => `${item.label}: ${item.message || item.status}`).join("; ") + ". Choose them on the Playback page." };
  }
  if (sent.some(([, item]) => item.status !== "applied")) {
    return { id: "stations", label, state: "pending", detail: "Selecting the stations…" };
  }
  return { id: "stations", label, state: "pass",
    detail: sent.map(([, item]) => `${item.label}: ${item.text}`).join(", ") + " selected." };
}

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
  if (model.stations) sections.push({ title: "Radio stations", lines: stationReviewLines(model.stations) });
  if (model.restore) sections.push({ title: "Radio stations (from the backup)", lines: restoreStationLines(model.restore.summary) });

  const impact = [];
  const restoreImpact = [];
  if (model.restore) {
    const summary = model.restore.summary || {};
    restoreImpact.push(`Restores the backup of ${summary.name || "this Pi"} from ${backupWhen(summary.created_at)}.`);
    if (!baseline.firstSetup) restoreImpact.push("Keeps a copy of the current state first, so the restore can be undone on the System page.");
    if (model.restore.identity === "backup") restoreImpact.push("This Pi takes over the identity of the Pi in the backup.");
  }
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
    if (!impact.length && model.restore) {
      // A restore always saves, so the editor counts it as a change; say what it really does.
      impact.push(model.restore.identical && !model.dirtyEdits
        ? "The configuration in the backup is the same as now: it stays as it is, and the backup's radio stations are selected again."
        : "Replaces the current configuration with the one above; nothing is removed and the connection stays as it is.");
    } else if (!impact.length) {
      // Names, visibility, poll interval or mappings only: nothing is removed and nothing reconnects.
      impact.push(model.dirty ? "Saves the changes above; nothing is removed and the connection stays as it is."
        : "No changes: the saved configuration stays as it is.");
    }
  }
  const starting = model.stations && !model.stations.skipped
    ? model.stations.outputs.filter((output) => {
      const choice = model.stations.choices[`${output.agent_id}/${output.output_id}`];
      return choice && choice.kind !== "keep" && !(choice.kind === "none" && !output.current)
        && !(choice.kind === "favorite" && output.current?.key === choice.key);
    }) : [];
  if (starting.length) {
    impact.push(`After saving, the chosen stations start on ${starting.map((output) => output.label).join(", ")}.`);
  }
  return { sections, impact: [...restoreImpact, ...impact] };
}

// Results after saving (I6): saved, gateway reachable, controller responding, playback agent and
// audio readiness, each from the System page's cached observations (/api/status/overview) with
// its age. Only an observation made after the save counts; unknown, stale or skipped is no pass.
const RESULT_STATES = { pass: "OK", fail: "Problem", pending: "Waiting", unknown: "Not known", skipped: "Skipped", info: "Note" };
// Right after the save the chosen stations start: for a few seconds an output is still stopped
// while it should play, or its audio route is not checked yet. Within this time a report short of
// "ok" reads as waiting, not as a problem.
const AUDIO_SETTLE_MS = 60000;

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
    results.push({ id: "agent", label: "Playback agent", state: "fail", detail: `Unreachable${lastReport}. See the System page.` });
  } else {
    results.push({ id: "agent", label: "Playback agent", state: "unknown", detail: "Not reported." });
  }
  if (agent.status !== "ok") {
    results.push({ id: "audio", label: "Audio readiness", state: "unknown", detail: "Not reported while the playback agent is unavailable." });
  } else if (!audio.reported) {
    results.push({ id: "audio", label: "Audio readiness", state: "unknown", detail: "The agent has not reported its audio hardware." });
  } else if (audio.level === "ok") {
    results.push({ id: "audio", label: "Audio readiness", state: "pass", detail: `Sound card and ${audio.outputs} outputs reported ready.` });
  } else if (Number.isFinite(savedAt) && now - savedAt < AUDIO_SETTLE_MS) {
    results.push({ id: "audio", label: "Audio readiness", state: "pending", detail: "The outputs are starting; checking again." });
  } else {
    results.push({ id: "audio", label: "Audio readiness", state: "fail", detail: "The agent reports audio problems; see the System page." });
  }
  return results;
}

// ---------------------------------------------------------------- restore from a backup
// docs/plans/general_open_backup-and-restore.md: one workflow for a new card and an installed Pi.
// The backup is checked by the Pi, shown, loaded into the editor and saved with the editor's own
// save; afterwards its stations go to the playback agents like the setup's chosen stations.

const RESTORE_STEPS = [
  { id: "welcome", label: "Welcome" },
  { id: "password", label: "Administrator" },
  { id: "restore-file", label: "Backup file" },
  { id: "restore-summary", label: "Check the backup" },
  { id: "connection", label: "Connection" },
  { id: "controllers", label: "Controllers" },
  { id: "zones", label: "Zones" },
  { id: "inputs", label: "Inputs" },
  { id: "review", label: "Review and restore" },
];

function backupWhen(value) {
  const date = new Date(value || "");
  if (Number.isNaN(date.getTime())) return "an unknown date";
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function restoreStationLines(summary) {
  const stations = (summary?.stations || []).filter((item) => item.station);
  const lines = stations.map((item) => `${item.label}: ${item.station}`);
  if (summary?.favorites) lines.push(`${summary.favorites} favorite${summary.favorites === 1 ? "" : "s"}`);
  return lines.length ? lines : ["None in the backup."];
}

// What the step "Check the backup" shows for a POST /api/admin/backup/check answer.
function restoreSummary(check, firstSetup) {
  const summary = check?.summary || {};
  const list = (items) => (items && items.length ? items : ["None"]);
  const sections = [
    { title: "Backup", lines: [`${summary.name || "Pi"}, made ${backupWhen(summary.created_at)}`
      + (summary.software_version ? ` with version ${summary.software_version}` : "")] },
    { title: `Rooms (${(summary.rooms || []).length})`, lines: list(summary.rooms) },
    { title: `Sources (${(summary.sources || []).length})`, lines: list(summary.sources) },
  ];
  if ((summary.shortcuts || []).length) sections.push({ title: `Shortcuts (${summary.shortcuts.length})`, lines: summary.shortcuts });
  sections.push({ title: "Radio stations", lines: restoreStationLines(summary) });
  if (summary.channel) {
    sections.push({ title: "Updates", lines: [summary.channel === "stable" ? "Stable releases" : "Development builds"] });
  }
  if (!firstSetup && (check?.changes || []).length) sections.push({ title: "Compared with now", lines: check.changes });
  return sections;
}

// How the backup's stations reach this Pi's playback agents: TuneIn favorites that are missing are
// added, and each output that had a station gets it again (by TuneIn ID where the agent allows it,
// otherwise by a favorite this Pi has). Outputs that do not exist here are listed as missing.
function restoreStationPlan(backup, playback) {
  const outputs = stationOutputs(playback);
  const choices = {};
  const favorites = [];
  const missing = [];
  for (const agent of backup?.agents || []) {
    const live = (playback?.agents || []).some((item) => item.agent_id === agent.agent_id && item.status === "ok" && item.snapshot);
    const known = stationFavorites(playback, agent.agent_id).map((item) => item.key);
    if (live) {
      for (const favorite of agent.favorites || []) {
        if (favorite.type === "tunein" && favorite.station_id && !known.includes(favorite.key)) {
          favorites.push({ agent_id: agent.agent_id, station_id: favorite.station_id, name: favorite.name });
        }
      }
    }
    for (const saved of agent.outputs || []) {
      if (!saved.station) continue;
      const output = outputs.find((item) => item.agent_id === agent.agent_id && item.output_id === saved.output_id);
      if (!output) {
        missing.push(saved.label);
        continue;
      }
      if (output.current && saved.station.key && output.current.key === saved.station.key) continue;
      const key = `${output.agent_id}/${output.output_id}`;
      if (saved.station.station_id && output.tunein) {
        choices[key] = { kind: "tunein", id: saved.station.station_id, name: saved.station.name };
      } else if (saved.station.key && known.includes(saved.station.key)) {
        choices[key] = { kind: "favorite", key: saved.station.key, name: saved.station.name };
      } else {
        missing.push(saved.label);
      }
    }
  }
  return { outputs, choices, skipped: false, found: [], favorites, missing };
}

// The results' rows of a restore, from the save's "restore" answer.
function restoreResults(outcome, check, firstSetup) {
  const summary = check?.summary || {};
  const notes = outcome?.notes || [];
  const rows = [{ id: "restore", label: "Backup restored", state: notes.length ? "fail" : "pass",
    detail: `${summary.name || "Pi"} from ${backupWhen(summary.created_at)}.${notes.length ? ` ${notes.join(" ")}` : ""}` }];
  if (outcome?.safety_copy) {
    rows.push({ id: "safety", label: "Safety copy", state: "pass",
      detail: "The state before the restore was kept: Undo the last restore on the System page brings it back." });
  }
  if (firstSetup) {
    rows.push({ id: "certificate", label: "Trust this Pi", state: "info",
      detail: "This Pi has a new certificate. Browsers and phones that trusted the old Pi must trust it once: open /ca/ on each device and compare the fingerprint." });
  }
  return rows;
}

function favoritesResult(plan, outcomes) {
  const label = "Favorites";
  if (!plan?.favorites?.length) return null;
  const sent = Object.values(outcomes || {});
  const failed = sent.filter((item) => item.status !== "applied" && item.status !== "queued");
  if (sent.some((item) => item.status === "queued")) return { id: "favorites", label, state: "pending", detail: "Adding the favorites…" };
  if (failed.length) return { id: "favorites", label, state: "fail", detail: `${failed.map((item) => item.label).join(", ")} could not be added.` };
  return { id: "favorites", label, state: "pass", detail: `${sent.length} added.` };
}

if (typeof module !== "undefined") {
  module.exports = { RESTORE_STEPS, restoreSummary, restoreStationPlan, restoreResults, favoritesResult, restoreStationLines,
    SETUP_SHUTDOWN_TEXT, SETUP_STEPS, setupShutdownNeedsLogin, RESULT_STATES, AUDIO_SETTLE_MS, setupStepText, validateSetupStep, setupReview, setupResults,
    stationOutputs, stationsUnreachable, stationFavorites, stationOperation, stationReviewLines, stationResult, controlRevision };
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
  const stationsPanel = document.getElementById("setupStations");
  const stationList = document.getElementById("setupStationList");
  const stationSearch = document.getElementById("setupStationSearch");
  const stationResults = document.getElementById("setupStationResults");
  let playback = null;       // /api/playback when the stations step was shown
  let stations = null;       // {outputs, choices, skipped, found}
  let outcomes = {};         // the station operations after saving, by output
  let lastOverview = null;
  const back = document.getElementById("setupBack");
  const next = document.getElementById("setupNext");
  const leave = document.getElementById("setupLeave");
  const power = document.getElementById("setupPower");
  const powerToggle = document.getElementById("setupShutdown");
  const powerConfirm = document.getElementById("setupShutdownConfirm");
  const powerText = document.getElementById("setupShutdownText");
  const powerNow = document.getElementById("setupShutdownNow");
  const powerCancel = document.getElementById("setupShutdownCancel");
  let shuttingDown = false;
  const again = document.getElementById("setupAgain");
  const resultList = document.getElementById("setupResults");
  const restoreChoice = document.getElementById("setupRestoreChoice");
  const restoreStart = document.getElementById("setupRestoreStart");
  const restoreFile = document.getElementById("setupRestoreFile");
  const restoreInput = document.getElementById("setupRestoreInput");
  const restoreSummaryBox = document.getElementById("setupRestoreSummary");
  const restoreDetails = document.getElementById("setupRestoreDetails");
  const restoreIdentity = document.getElementById("setupRestoreIdentity");
  // The restore in progress: {check (the Pi's answer), loaded (shown in the editor), outcome}; null otherwise.
  let restore = null;
  let restorePlan = null;
  let favoriteOutcomes = {};
  const activeSteps = () => (restore ? RESTORE_STEPS : SETUP_STEPS);
  const identityChoice = () => document.querySelector('input[name="setupRestoreIdentity"]:checked')?.value || "backup";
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
    stations: restore ? null : stations,
    // Edits made in the steps after the backup was loaded (the editor's baseline is the backup then).
    dirtyEdits: typeof hasFieldChanges === "function" ? hasFieldChanges() : true,
    restore: restore?.check ? { summary: restore.check.summary, identical: Boolean(restore.check.identical),
      identity: restore.check.identity?.differs ? identityChoice() : null } : null,
  });

  const context = () => ({
    firstSetup: Boolean(baseline?.firstSetup ?? configPayload?.config_required),
    managed: [configPayload?.effective_backend?.host?.source, configPayload?.effective_backend?.port?.source,
      configPayload?.effective_backend?.mode?.source].includes("environment"),
    outputs: (configPayload?.playback_outputs || []).length,
    playbackOutputs: stations ? stations.outputs.length : 0,
    playbackUnreachable: Boolean(stations?.unreachable),
    restore: Boolean(restore),
    undo: restore?.source === "undo",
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
    if (impact.length) nodes.push(impactList);  // never an empty box
    review.replaceChildren(...nodes);
  }

  const outputKey = (output) => `${output.agent_id}/${output.output_id}`;
  const randomKey = () => globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`;

  // While the step shows no outputs and they may still appear, it asks again every few seconds.
  const STATIONS_RETRY_MS = 3000;
  let stationsLoading = false;
  let stationsRetry = null;

  async function loadStations() {
    if (stationsLoading) return;
    stationsLoading = true;
    window.clearTimeout(stationsRetry);
    stationsRetry = null;
    try {
      const response = await apiFetch("/api/playback");
      playback = response.ok ? await response.json() : null;
    } catch {
      playback = null;
    } finally {
      stationsLoading = false;
    }
    const outputs = stationOutputs(playback);
    const unreachable = !outputs.length && stationsUnreachable(playback);
    stations = { outputs, unreachable, choices: stations?.choices || {}, skipped: stations?.skipped || false,
      found: stations?.found || [] };
    if (step === "stations") {
      render(false);
      if (unreachable) stationsRetry = window.setTimeout(() => {
        stationsRetry = null;
        if (step === "stations") loadStations();
      }, STATIONS_RETRY_MS);
    }
  }

  function renderStations() {
    const outputs = stations?.outputs || [];
    stationSearch.hidden = !outputs.some((output) => output.tunein);
    stationList.replaceChildren(...outputs.map((output) => {
      const row = document.createElement("label");
      row.className = "field setup-station-row";
      row.append(document.createTextNode(output.label));
      const select = document.createElement("select");
      const options = [];
      if (output.current) options.push(["keep", `Keep: ${output.current.name}`]);
      options.push(["none", "No station"]);
      for (const favorite of stationFavorites(playback, output.agent_id)) options.push([`favorite:${favorite.key}`, favorite.name]);
      if (output.tunein) for (const found of stations.found) options.push([`tunein:${found.id}`, `${found.name} (TuneIn)`]);
      for (const [value, text] of options) select.add(new Option(text, value));
      const choice = stations.choices[outputKey(output)];
      select.value = !choice ? (output.current ? "keep" : "none")
        : choice.kind === "favorite" ? `favorite:${choice.key}` : choice.kind === "tunein" ? `tunein:${choice.id}` : choice.kind;
      select.addEventListener("change", () => {
        const [kind, ...rest] = select.value.split(":");
        const value = rest.join(":");
        const favorite = stationFavorites(playback, output.agent_id).find((item) => item.key === value);
        const found = stations.found.find((item) => item.id === value);
        stations.choices[outputKey(output)] = kind === "favorite" ? { kind, key: value, name: favorite?.name || value }
          : kind === "tunein" ? { kind, id: value, name: found?.name || value } : { kind };
        stations.skipped = false;
      });
      row.append(select);
      return row;
    }));
  }

  async function searchStations(event) {
    event.preventDefault();
    const query = document.getElementById("setupStationQuery").value.trim();
    stationResults.replaceChildren();
    try {
      const response = await apiFetch(`/api/playback/catalogs/tunein/search?q=${encodeURIComponent(query)}`);
      const body = await response.json();
      if (!response.ok) {
        showError(body?.error?.message || "The TuneIn search is unavailable.");
        return;
      }
      showError("");
      const found = (body.stations || []).slice(0, 8);
      if (!found.length) stationResults.append(Object.assign(document.createElement("li"), { textContent: "No station found." }));
      for (const item of found) {
        const entry = document.createElement("li");
        const add = Object.assign(document.createElement("button"), { type: "button", className: "setup-leave", textContent: "Add to the list" });
        add.addEventListener("click", () => {
          if (!stations.found.some((other) => other.id === item.id)) stations.found.push({ id: item.id, name: item.name });
          renderStations();
          add.disabled = true;
        });
        entry.append(document.createTextNode(`${item.name}${item.description ? ` – ${item.description}` : ""} `), add);
        stationResults.append(entry);
      }
    } catch {
      showError("The TuneIn search is unavailable. Check the connection and retry.");
    }
  }

  // After saving: one operation per output that changes, one after another (each needs the
  // current revisions), each followed until it ends. Results show the outcome.
  async function fetchPlayback() {
    try {
      const response = await apiFetch("/api/playback");
      return response.ok ? await response.json() : null;
    } catch {
      return null;
    }
  }

  const pause = (milliseconds) => new Promise((resolve) => window.setTimeout(resolve, milliseconds));

  // The web app's snapshot follows the agent a moment later: after an applied operation (or a
  // conflict), wait until the output's control revision moved on from ``used`` (5 s at most).
  async function freshPlayback(output, used) {
    let playback = await fetchPlayback();
    for (let attempt = 0; used && attempt < 10 && controlRevision(playback, output) === used; attempt += 1) {
      await pause(500);
      playback = await fetchPlayback();
    }
    return playback;
  }

  // A restore adds the backup's TuneIn favorites that this Pi lacks, one after another, each with the
  // current revisions (any output's control revision: it is host-wide) and followed until it ends.
  async function applyFavorites() {
    favoriteOutcomes = {};
    let used = null;
    for (const favorite of restorePlan?.favorites || []) {
      const key = `${favorite.agent_id}/${favorite.station_id}`;
      favoriteOutcomes[key] = { label: favorite.name, status: "queued" };
      renderAllResults();
      for (let attempts = 1; ; attempts += 1) {
        const fresh = await fetchPlayback();
        const agent = (fresh?.agents || []).find((item) => item.agent_id === favorite.agent_id);
        const revision = agent?.snapshot?.outputs?.[0]?.control_revision;
        if (!agent?.snapshot || !revision || revision === used) {
          if (attempts < 10) {
            await pause(500);
            continue;
          }
          favoriteOutcomes[key].status = "error";
          break;
        }
        try {
          const response = await apiFetch(`/api/playback/agents/${encodeURIComponent(favorite.agent_id)}/favorites/operations`, {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action: "add_favorite", station_id: favorite.station_id, station_name: favorite.name,
              expected_config_revision: agent.snapshot.config_revision, expected_control_revision: revision,
              idempotency_key: randomKey() }) });
          const body = await response.json();
          used = revision;
          if (response.status === 409 && attempts < 3) continue;
          if (response.status !== 202) throw new Error(body?.error?.message || `refused (${response.status})`);
          const identity = body.operation?.id;
          const started = Date.now();
          let status = body.operation?.status || "queued";
          while (!["applied", "failed", "expired", "superseded", "outcome_unknown"].includes(status) && Date.now() - started < 30000) {
            await pause(1000);
            const poll = await apiFetch(`/api/playback/agents/${encodeURIComponent(favorite.agent_id)}/operations/${encodeURIComponent(identity)}`);
            status = (await poll.json())?.operation?.status || status;
          }
          favoriteOutcomes[key].status = status === "queued" ? "outcome_unknown" : status;
        } catch {
          favoriteOutcomes[key].status = "error";
        }
        break;
      }
      renderAllResults();
    }
  }

  // After saving: one operation per output that changes, one after another (each needs the
  // current revisions), each followed until it ends. A revision conflict (409: the snapshot was
  // older than the agent) is retried with fresh revisions and a new key, up to three times.
  async function applyStations() {
    outcomes = {};
    if (!stations || stations.skipped) return;
    let used = null;  // the control revision of the last operation sent
    for (const output of stations.outputs) {
      const choice = stations.choices[outputKey(output)];
      const key = outputKey(output);
      let attempts = 0;
      for (;;) {
        attempts += 1;
        const fresh = await freshPlayback(output, used);
        const operation = stationOperation(fresh, output, choice, randomKey());
        if (!operation) break;
        outcomes[key] = outcomes[key] || { label: output.label, text: choiceText(output, choice), status: "queued" };
        renderAllResults();
        try {
          const response = await apiFetch(operation.path, { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify(operation.body) });
          const body = await response.json();
          used = operation.body.expected_control_revision;
          if (response.status === 409 && attempts < 3) continue;
          if (response.status !== 202) throw new Error(body?.error?.message || `refused (${response.status})`);
          const identity = body.operation?.id;
          const started = Date.now();
          let status = body.operation?.status || "queued";
          while (!["applied", "failed", "expired", "superseded", "outcome_unknown"].includes(status) && Date.now() - started < 30000) {
            await pause(1000);
            const poll = await apiFetch(`/api/playback/agents/${encodeURIComponent(output.agent_id)}/operations/${encodeURIComponent(identity)}`);
            status = (await poll.json())?.operation?.status || status;
          }
          outcomes[key].status = ["applied", "failed", "expired", "superseded", "outcome_unknown"].includes(status) ? status : "outcome_unknown";
        } catch (problem) {
          Object.assign(outcomes[key], { status: "error", message: problem.message || "the request failed" });
        }
        break;
      }
      renderAllResults();
    }
    renderAllResults();
  }

  function renderAllResults() {
    if (step !== "done") return;
    const rows = [...setupResults(lastOverview, savedAt ?? NaN), stationResult(stations, outcomes)];
    if (restore?.check) {
      rows.unshift(...restoreResults(restore.outcome, restore.check, Boolean(baseline?.firstSetup)));
      const favorites = favoritesResult(restorePlan, favoriteOutcomes);
      if (favorites) rows.push(favorites);
      if (restorePlan?.missing?.length) {
        rows.push({ id: "missing", label: "Stations not restored", state: "info",
          detail: `${restorePlan.missing.join(", ")}: not on this Pi or not selectable here. Choose them on the Playback page.` });
      }
    }
    renderResults(rows);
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
    lastOverview = overview;
    renderAllResults();
    resultTimer = window.setTimeout(pollResults, RESULT_POLL_MS);
  }

  function showError(problem) {
    error.textContent = problem;
    error.hidden = !problem;
    if (problem) error.focus?.();
  }

  function render(focus = true) {
    // A restore never runs without an administrator password. Opened from a link (?restore=), the
    // setup starts at the file before the session is known; on a new card it moves to the password once.
    const admin = adminState();
    if (restore?.fromLink && admin?.known) {
      restore.fromLink = false;
      if (step === "restore-file" && admin.configured === false) step = "password";
    }
    guide.hidden = false;
    document.body.dataset.setupStep = step;
    const steps = activeSteps();
    const index = steps.findIndex((item) => item.id === step);
    const passwordDone = adminState()?.configured === true;
    stepList.replaceChildren(...steps.map((item, position) => {
      const entryItem = document.createElement("li");
      entryItem.textContent = item.label;
      if (position < index || step === "done" || (item.id === "password" && passwordDone)) entryItem.className = "is-done";
      if (item.id === step) entryItem.setAttribute("aria-current", "step");
      return entryItem;
    }));
    const label = step === "done" ? (restore ? "Backup restored" : "Setup saved") : steps[index].label;
    heading.textContent = step === "done" ? label : `Step ${index + 1} of ${steps.length}: ${label}`;
    paragraphs(text, setupStepText(step, context()));
    showError("");
    review.hidden = step !== "review";
    resultList.hidden = step !== "done";
    passwordForm.hidden = step !== "password";
    stationsPanel.hidden = step !== "stations";
    restoreChoice.hidden = step !== "welcome";
    restoreFile.hidden = step !== "restore-file" || restore?.source === "undo";
    restoreSummaryBox.hidden = step !== "restore-summary";
    if (step === "restore-summary") renderRestoreSummary();
    if (step === "stations") {
      if (stations === null || (!stations.outputs.length && stations.unreachable && !stationsRetry)) loadStations();
      renderStations();
    }
    if (step === "review") renderReview();
    // Never back into a password already set; the restore's first step goes back to the welcome instead.
    back.hidden = index <= 0 || (index === 2 && passwordDone && !restore);
    next.hidden = step === "review";
    next.disabled = busy;
    next.textContent = step === "done" ? "Close" : step === "welcome" ? (baseline?.firstSetup ? "Set up a new installation" : "Go through the setup again")
      : step === "password" ? "Set password" : step === "restore-file" ? "Check the file" : "Next";
    // No way out before the first setup is saved; with a configuration, Cancel returns to /config.
    leave.hidden = step === "done" || !baseline || baseline.firstSetup;
    // Only before the first save; afterwards the administrator shuts down on the System page.
    power.hidden = step === "done" || !baseline?.firstSetup;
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
    // From the System page: "Restore from a backup…" (?restore=file) or "Undo the last restore" (?restore=undo).
    const wanted = new URLSearchParams(window.location.search).get("restore");
    if (wanted === "file" || wanted === "undo") {
      restore = { check: null, loaded: false, outcome: null, source: wanted, fromLink: true };
      if (wanted === "undo") {
        step = "restore-file";
        render();
        // The check needs the administrator session (and its token), which may still be loading.
        const checkUndo = () => checkBackup("undo").then((ok) => {
          if (ok) {
            step = "restore-summary";
            render();
          }
        });
        if (adminState()?.elevated) {
          checkUndo();
        } else {
          const waitForAdmin = () => {
            if (!adminState()?.elevated) return;
            document.removeEventListener("admin-mode-changed", waitForAdmin);
            if (step === "restore-file") checkUndo();
          };
          document.addEventListener("admin-mode-changed", waitForAdmin);
        }
        return;
      }
      step = "restore-file";  // render() moves to the password step if none exists yet
    }
    render();
  }

  function goTo(index) {
    const steps = activeSteps();
    let target = steps[Math.min(Math.max(index, 0), steps.length - 1)].id;
    if (target === "password" && adminState()?.configured) {
      // Never into a password that exists: on to the step after it, or back to the welcome.
      target = index > steps.findIndex((item) => item.id === step) ? steps[index + 1].id : "welcome";
    }
    if (target === "welcome" && restore) leaveRestore();
    step = target;
    render();
  }

  // Back at the welcome: the restore is dropped, and a backup already shown in the editor is replaced
  // by the saved configuration again.
  function leaveRestore() {
    const shown = restore?.loaded;
    restore = null;
    restorePlan = null;
    restoreInput.value = "";
    if (shown && typeof fetchConfigEditor === "function") fetchConfigEditor();
  }

  function startRestore() {
    restore = { check: null, loaded: false, outcome: null };
    goTo(1);
  }

  function renderRestoreSummary() {
    const nodes = [];
    for (const section of restoreSummary(restore?.check, Boolean(baseline?.firstSetup))) {
      const group = document.createElement("section");
      group.className = "setup-review-group";
      const title = document.createElement("h3");
      title.textContent = section.title;
      const list = document.createElement("ul");
      for (const line of section.lines) list.appendChild(Object.assign(document.createElement("li"), { textContent: line }));
      group.append(title, list);
      nodes.push(group);
    }
    restoreDetails.replaceChildren(...nodes);
    restoreIdentity.hidden = !restore?.check?.identity?.differs;
  }

  const readFile = (file) => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1] || "");
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });

  // The Pi checks the file (or the safety copy) completely; nothing is written yet.
  async function checkBackup(source) {
    busy = true;
    next.disabled = true;
    showError("");
    try {
      let body = {};
      let path = "/api/admin/backup/safety-copy/check";
      if (source !== "undo") {
        const file = restoreInput.files?.[0];
        if (!file) {
          showError("Choose the backup file first.");
          return false;
        }
        if (file.size > 1024 * 1024) {
          showError("This file is too large to be a backup of this Pi.");
          return false;
        }
        body = { file: await readFile(file) };
        path = "/api/admin/backup/check";
      }
      const token = typeof window.adminCsrfToken === "function" ? window.adminCsrfToken() : null;
      const response = await apiFetch(path, { method: "POST", timeoutMs: 30000, body: JSON.stringify(body),
        headers: { "Content-Type": "application/json", ...(token ? { "X-CSRF-Token": token } : {}) } });
      const answer = await response.json().catch(() => null);
      if (response.status === 401 && typeof window.adminLogin === "function") {
        window.adminLogin({ reason: "Restore a backup", onSuccess: () => move(1) });
        return false;
      }
      if (!response.ok) {
        showError(answer?.error?.message || `The backup could not be checked (${response.status}).`);
        return false;
      }
      restore.check = answer;
      restore.loaded = false;
      return true;
    } catch {
      showError("The backup could not be checked. Check the connection and try again.");
      return false;
    } finally {
      busy = false;
      next.disabled = false;
    }
  }

  // Sent with the editor's save while a restore is on its last step (config.js).
  window.setupRestoreHeaders = () => {
    if (!restore?.check || step !== "review") return {};
    return { "X-Restore-Token": restore.check.token,
      ...(restore.check.identity?.differs ? { "X-Restore-Identity": identityChoice() } : {}) };
  };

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
    const steps = activeSteps();
    const index = steps.findIndex((item) => item.id === step);
    if (offset > 0) {
      const problem = validateSetupStep(step, model());
      if (problem) {
        showError(problem);
        return;
      }
      if (step === "password" && !(await setPassword())) return;
      if (step === "restore-file" && !(await checkBackup(restore?.source))) return;
      if (step === "restore-summary") {
        // Shown in the editor once; Back and Next afterwards keep the edits made in the steps.
        if (!restore.loaded) {
          loadEditorDraft(restore.check.editor);
          restore.loaded = true;
        }
        step = "review";
        render();
        return;
      }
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
    const showPowerConfirm = (shown) => {
      powerConfirm.hidden = !shown;
      powerToggle.setAttribute("aria-expanded", String(shown));
      if (shown) powerText.textContent = SETUP_SHUTDOWN_TEXT.confirm;
    };
    const askLogin = () => {
      if (typeof window.adminLogin !== "function") return false;
      window.adminLogin({ reason: "Shut down the Pi", onSuccess: () => showPowerConfirm(true) });
      return true;
    };
    powerToggle.addEventListener("click", () => {
      if (shuttingDown) return;
      if (powerConfirm.hidden && setupShutdownNeedsLogin(adminState()) && askLogin()) return;
      showPowerConfirm(powerConfirm.hidden);
    });
    powerCancel.addEventListener("click", () => showPowerConfirm(false));
    powerNow.addEventListener("click", async () => {
      powerNow.disabled = true;
      powerCancel.disabled = true;
      const token = typeof window.adminCsrfToken === "function" ? window.adminCsrfToken() : null;
      try {
        const response = await apiFetch("/api/setup/shutdown", {
          method: "POST", timeoutMs: 20000, body: "{}",
          headers: { "Content-Type": "application/json", ...(token ? { "X-CSRF-Token": token } : {}) },
        });
        const body = await response.json().catch(() => null);
        if (response.status === 401) {  // the session ended meanwhile: sign in, then confirm again
          showPowerConfirm(false);
          if (askLogin()) return;
        }
        if (!response.ok) {
          showPowerConfirm(true);
          powerText.textContent = body?.error?.message || `The Pi could not be shut down (${response.status}).`;
          return;
        }
        shuttingDown = true;
        powerText.textContent = SETUP_SHUTDOWN_TEXT.done;
        powerNow.hidden = true;
        powerCancel.hidden = true;
        for (const button of [back, next, leave, powerToggle]) button.disabled = true;
      } catch {
        powerText.textContent = "The Pi did not answer. Check the connection and try again.";
      } finally {
        if (!shuttingDown) {
          powerNow.disabled = false;
          powerCancel.disabled = false;
        }
      }
    });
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
    document.addEventListener("config-saved", async (event) => {
      step = "done";
      savedClientAt = Date.now();
      savedAt = null;
      lastOverview = null;
      if (restore) restore.outcome = event.detail?.restore || null;
      renderResults(setupResults(null, NaN).slice(0, 1));
      render();
      pollResults();
      if (restore?.check) {
        // The backup's stations: missing favorites first, then each output's station.
        restorePlan = restoreStationPlan(restore.check.stations, await fetchPlayback());
        stations = restorePlan;
        await applyFavorites();
      }
      applyStations();
    });
    restoreStart.addEventListener("click", startRestore);
    stationSearch.addEventListener("submit", searchStations);
    document.getElementById("setupStationsSkip").addEventListener("click", () => {
      if (stations) stations.skipped = true;
      move(1);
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
