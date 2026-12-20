// Backup and restore in the web UI (docs/plans/general_open_backup-and-restore.md): the System page
// panel (web/static/backup.js) and the restore in the guided setup (web/static/config_setup.js).
const assert = require("node:assert/strict");
const test = require("node:test");

const { backupPanelView } = require("../web/static/backup.js");
const {
  RESTORE_STEPS, SETUP_STEPS, setupStepText, setupReview, restoreSummary, restoreStationPlan, restoreResults,
  favoritesResult,
} = require("../web/static/config_setup.js");

const CHECK = {
  token: "t",
  summary: {
    name: "musicpi", created_at: "2026-12-08T10:00:00Z", software_version: "1.0.0", channel: "stable",
    rooms: ["Living Room", "Kitchen"], sources: ["Radio"], shortcuts: [], favorites: 2,
    stations: [{ agent_id: "musicpi", output_id: "radio1", label: "Radio 1", station: "Hitradio Ö3" },
      { agent_id: "musicpi", output_id: "radio2", label: "Radio 2", station: null }],
  },
  identity: { backup: "a".repeat(32), current: "b".repeat(32), differs: true },
  changes: ["2 rooms instead of 1"],
  stations: { agents: [{
    agent_id: "musicpi",
    favorites: [{ key: "tunein:s8007", name: "Hitradio Ö3", type: "tunein", station_id: "s8007" },
      { key: "url:local", name: "Local", type: "url", station_id: null }],
    outputs: [{ output_id: "radio1", label: "Radio 1", station: { key: "tunein:s8007", station_id: "s8007", name: "Hitradio Ö3" } },
      { output_id: "radio3", label: "Radio 3", station: { key: "url:local", station_id: null, name: "Local" } },
      { output_id: "gone", label: "Old output", station: { key: "tunein:s1", station_id: "s1", name: "Gone FM" } }],
  }] },
};

const playback = ({ tunein = true, favorites = [] } = {}) => ({ agents: [{
  agent_id: "musicpi", status: "ok",
  write_operations: ["select_favorite", ...(tunein ? ["set_tunein_station"] : [])],
  snapshot: {
    config_revision: "c".repeat(64),
    favorites: { stations: favorites },
    outputs: [{ id: "radio1", label: "Radio 1", control_revision: "d".repeat(64), selection: {} },
      { id: "radio3", label: "Radio 3", control_revision: "d".repeat(64), selection: {} }],
  },
}] });

test("the restore has its own steps: the backup instead of the stations step", () => {
  assert.deepEqual(RESTORE_STEPS.map((step) => step.id), ["welcome", "password", "restore-file", "restore-summary",
    "connection", "controllers", "zones", "inputs", "review"]);
  assert.ok(!RESTORE_STEPS.some((step) => step.id === "stations"), "stations come from the backup");
  assert.deepEqual(SETUP_STEPS.map((step) => step.id).slice(0, 3), ["welcome", "password", "connection"], "unchanged");
  assert.match(setupStepText("welcome", { firstSetup: true }).join(" "), /Restore from a backup/);
  assert.match(setupStepText("restore-summary", { firstSetup: false }).join(" "), /undone on the System page/);
  assert.match(setupStepText("restore-file", { undo: true }).join(" "), /safety copy/);
  assert.match(setupStepText("review", { restore: true }).join(" "), /restores this configuration/);
});

test("the summary shows what the backup holds and, on an installed Pi, what changes", () => {
  const titles = (sections) => sections.map((section) => section.title);
  const installed = restoreSummary(CHECK, false);
  assert.deepEqual(titles(installed), ["Backup", "Rooms (2)", "Sources (1)", "Radio stations", "Updates", "Compared with now"]);
  assert.match(installed[0].lines[0], /^musicpi, made .* with version 1\.0\.0$/);
  assert.deepEqual(installed.find((section) => section.title === "Radio stations").lines, ["Radio 1: Hitradio Ö3", "2 favorites"]);
  assert.deepEqual(installed.at(-1).lines, ["2 rooms instead of 1"]);
  assert.ok(!titles(restoreSummary(CHECK, true)).includes("Compared with now"), "a new card has nothing to compare");
});

test("stations go back by TuneIn ID, missing favorites are added, unknown outputs are listed", () => {
  const plan = restoreStationPlan(CHECK.stations, playback());
  assert.deepEqual(plan.favorites, [{ agent_id: "musicpi", station_id: "s8007", name: "Hitradio Ö3" }]);
  assert.deepEqual(plan.choices["musicpi/radio1"], { kind: "tunein", id: "s8007", name: "Hitradio Ö3" });
  assert.equal(plan.choices["musicpi/radio3"], undefined, "a URL favorite this Pi lacks cannot be selected");
  assert.deepEqual(plan.missing, ["Radio 3", "Old output"]);

  const withFavorite = restoreStationPlan(CHECK.stations, playback({
    tunein: false, favorites: [{ key: "url:local", name: "Local" }, { key: "tunein:s8007", name: "Ö3" }] }));
  assert.deepEqual(withFavorite.favorites, [], "known favorites are not added again");
  assert.deepEqual(withFavorite.choices["musicpi/radio3"], { kind: "favorite", key: "url:local", name: "Local" });
  assert.deepEqual(withFavorite.choices["musicpi/radio1"], { kind: "favorite", key: "tunein:s8007", name: "Hitradio Ö3" },
    "without TuneIn selection, an existing favorite");

  const offline = restoreStationPlan(CHECK.stations, { agents: [{ agent_id: "musicpi", status: "unavailable" }] });
  assert.deepEqual(offline.favorites, []);
  assert.equal(offline.missing.length, 3);
});

test("the review names the backup and the safety copy, and the results the certificate on a new card", () => {
  const model = {
    fields: { mode: "tcp", host: "gw", port: 6666, device: "", baud: 19200, poll: 2 },
    controllers: [{ id: 1, zone_count: 6 }], zones: [], sources: [], shortcuts: [], outputs: [], stations: null,
    restore: { summary: CHECK.summary, identity: "backup" },
  };
  const installed = setupReview(model, { firstSetup: false, fields: model.fields, zones: [], sources: [] });
  assert.match(installed.impact.join(" "), /Restores the backup of musicpi/);
  assert.match(installed.impact.join(" "), /Keeps a copy of the current state/);
  assert.match(installed.impact.join(" "), /takes over the identity/);
  assert.ok(installed.sections.some((section) => section.title === "Radio stations (from the backup)"));
  assert.doesNotMatch(setupReview(model, { firstSetup: true }).impact.join(" "), /Keeps a copy/);
  assert.match(installed.impact.join(" "), /Replaces the current configuration/);

  // A backup equal to the saved configuration: said plainly, unless it was edited in the steps.
  const same = { ...model, restore: { ...model.restore, identical: true }, dirtyEdits: false };
  const baseline = { firstSetup: false, fields: model.fields, zones: [], sources: [] };
  assert.match(setupReview(same, baseline).impact.join(" "), /the same as now/);
  assert.doesNotMatch(setupReview({ ...same, dirtyEdits: true }, baseline).impact.join(" "), /the same as now/);

  const fresh = restoreResults({ safety_copy: false, notes: [] }, CHECK, true);
  assert.deepEqual(fresh.map((row) => [row.id, row.state]), [["restore", "pass"], ["certificate", "info"]]);
  const again = restoreResults({ safety_copy: true, notes: ["The release channel was not changed: busy"] }, CHECK, false);
  assert.deepEqual(again.map((row) => [row.id, row.state]), [["restore", "fail"], ["safety", "pass"]]);
  assert.match(again[0].detail, /release channel was not changed/);
});

test("the favorites row follows the operations", () => {
  const plan = { favorites: [{ name: "Ö3" }] };
  assert.equal(favoritesResult({ favorites: [] }, {}), null);
  assert.equal(favoritesResult(plan, { a: { label: "Ö3", status: "queued" } }).state, "pending");
  assert.equal(favoritesResult(plan, { a: { label: "Ö3", status: "applied" } }).state, "pass");
  assert.match(favoritesResult(plan, { a: { label: "Ö3", status: "failed" } }).detail, /Ö3 could not be added/);
});

test("the Status panel says whether a backup is due and offers the undo after a restore", () => {
  assert.deepEqual(backupPanelView(null).pill, ["Checking…", "unknown"]);
  assert.equal(backupPanelView({ available: false }).download, false);
  const never = backupPanelView({ available: true, last_download_at: null, changed_since_download: true, safety_copy: null });
  assert.deepEqual(never.pill, ["No backup", "warning"]);
  assert.match(never.lines[0], /No backup has been downloaded/);
  const stale = backupPanelView({ available: true, last_download_at: "2026-12-08T10:00:00Z", changed_since_download: true });
  assert.deepEqual(stale.pill, ["Back up again", "warning"]);
  assert.match(stale.lines[1], /changed since then/);
  const fresh = backupPanelView({ available: true, last_download_at: "2026-12-08T10:00:00Z", changed_since_download: false,
    safety_copy: { created_at: "2026-12-08T11:00:00Z", valid: true } });
  assert.deepEqual(fresh.pill, ["Backed up", "ok"]);
  assert.equal(fresh.safety.valid, true);
  assert.match(fresh.safety.text, /Before the last restore/);
  assert.equal(backupPanelView({ available: true, safety_copy: { valid: false } }).safety.valid, false);
});
