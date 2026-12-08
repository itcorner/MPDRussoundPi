// Guided setup (web/static/config_setup.js, I5): step validation, review and texts.
const assert = require("node:assert/strict");
const test = require("node:test");

const { SETUP_STEPS, setupStepText, validateSetupStep, setupReview } = require("../web/static/config_setup.js");

const fields = { mode: "tcp", host: "russound-ser2net", port: 6666, device: "", baud: 19200, poll: 2 };
const zone = (number, name, enabled = true, visible = true) => ({ controller: 1, zone: number, name, enabled, visible, keypad_id: 1 });
const source = (id, name, enabled = true, playback_output = null) => ({ id, name, enabled, playback_output });
const model = (overrides = {}) => ({
  fields, controllers: [{ id: 1, zone_count: 6 }],
  zones: [zone(1, "Kitchen"), zone(2, "Office", false)], sources: [source(1, "Radio"), source(2, "TV", false)],
  shortcuts: [], outputs: [], dirty: true, ...overrides,
});

test("the steps end with the review; nothing before it saves", () => {
  assert.deepEqual(SETUP_STEPS.map((step) => step.id), ["welcome", "password", "connection", "controllers", "zones", "inputs", "stations", "review"]);
});

test("each step checks only its own values", () => {
  assert.equal(validateSetupStep("welcome", model({ controllers: [] })), "");
  const password = (first, second = first, allowShort = false) => model({ password: { first, second, allowShort } });
  assert.equal(validateSetupStep("password", password("correct horse battery")), "");
  assert.match(validateSetupStep("password", password("short")), /at least 12 characters/);
  assert.match(validateSetupStep("password", password("4711")), /accept a short password/);
  assert.equal(validateSetupStep("password", password("4711", "4711", true)), "");
  assert.match(validateSetupStep("password", password("123", "123", true)), /at least 4/);
  assert.match(validateSetupStep("password", password("correct horse battery", "correct horse batterY")), /differ/);
  assert.equal(validateSetupStep("connection", model()), "");
  assert.match(validateSetupStep("connection", model({ fields: { ...fields, host: " " } })), /address of the gateway/);
  assert.match(validateSetupStep("connection", model({ fields: { ...fields, port: 70000 } })), /TCP port/);
  assert.match(validateSetupStep("connection", model({ fields: { ...fields, mode: "serial" } })), /serial device/);
  assert.equal(validateSetupStep("connection", model({ fields: { ...fields, mode: "serial", host: "", device: "/dev/ttyUSB0" } })), "");
  assert.match(validateSetupStep("connection", model({ fields: { ...fields, poll: 0.5 } })), /poll interval/);
  assert.match(validateSetupStep("controllers", model({ controllers: [] })), /at least one controller/);
  assert.match(validateSetupStep("zones", model({ zones: [zone(1, "Kitchen", false)] })), /at least one zone/);
  assert.match(validateSetupStep("zones", model({ zones: [zone(4, " ")] })), /Name zone 4 of controller 1/);
  assert.match(validateSetupStep("inputs", model({ sources: [source(1, "Radio", false)] })), /at least one input/);
  assert.match(validateSetupStep("inputs", model({ sources: [source(3, "")] })), /Name input 3/);
});

test("the first setup's review lists what is saved and that it creates the configuration", () => {
  const { sections, impact } = setupReview(model({
    zones: [zone(1, "Kitchen"), zone(2, "Cellar", true, false)],
    sources: [source(1, "Radio", true, { agent_id: "pi", output_id: "zone1" })],
    outputs: [{ agent_id: "pi", output_id: "zone1" }],
  }), { firstSetup: true });
  assert.deepEqual(sections.map((section) => section.title), ["Connection", "Controllers", "Zones (2)", "Inputs (1)"]);
  assert.deepEqual(sections[0].lines, ["TCP gateway russound-ser2net:6666", "Status read every 2 s"]);
  assert.match(sections[2].lines[1], /Cellar .*hidden on the Rooms page/);
  assert.equal(sections[3].lines[0], "Radio (input 1), playback output zone1");
  assert.match(impact[0], /^Creates the configuration/);
});

test("revisiting names removed zones and inputs, reconnects and affected shortcuts", () => {
  const baseline = {
    firstSetup: false, fields,
    zones: [zone(1, "Kitchen"), zone(2, "Office")], sources: [source(1, "Radio"), source(2, "TV")],
  };
  const { impact } = setupReview(model({
    fields: { ...fields, host: "192.168.1.50" },
    zones: [zone(1, "Kitchen"), zone(2, "Office", false)],
    sources: [source(1, "Radio"), source(2, "TV", false)],
    shortcuts: [{ id: "a", name: "Evening", source: 1, zone_addresses: [{ controller: 1, zone: 2 }] }],
  }), baseline);
  assert.deepEqual(impact, [
    "The connection changes: the web app reconnects to the controller.",
    "Zones no longer enabled: Office.",
    "Inputs no longer enabled: TV.",
    'Shortcut "Evening" refers to a zone or input that is no longer enabled.',
  ]);
  const unchanged = setupReview(model({ zones: baseline.zones, sources: baseline.sources, dirty: false }), baseline);
  assert.deepEqual(unchanged.impact, ["No changes: the saved configuration stays as it is."]);
});

test("texts follow the situation and never promise more than a saved configuration", () => {
  assert.match(setupStepText("welcome", { firstSetup: true }).join(" "), /creates the configuration/);
  assert.match(setupStepText("welcome", { firstSetup: false }).join(" "), /current configuration/);
  for (const first of [true, false]) {
    assert.match(setupStepText("welcome", { firstSetup: first }).at(-1), /saved only when you finish setup/);
  }
  assert.match(setupStepText("connection", { managed: true }).join(" "), /marked Environment/);
  assert.match(setupStepText("inputs", { outputs: 0 }).join(" "), /No playback outputs are known yet/);
  assert.match(setupStepText("inputs", { outputs: 2 }).join(" "), /not tested/);
  assert.doesNotMatch(SETUP_STEPS.map((step) => setupStepText(step.id, {}).join(" ")).join(" "), /audible|verified/i);
});

// Results after saving (I6).
const { setupResults, RESULT_STATES } = require("../web/static/config_setup.js");
const SAVED = Date.parse("2026-11-29T18:00:00Z") + 400;  // the save, in the Pi's clock
const overview = ({ link = "responding", observed = "2026-11-29T18:00:03+00:00", agent = { status: "not_configured" }, audio,
  generated = "2026-11-29T18:00:05+00:00" } = {}) => ({
  generated_at: generated,
  sections: [
    { id: "web", facts: undefined },
    { id: "gateway", facts: { link, observed_at: observed } },
    { id: agent.status === "not_configured" ? "agent" : "agent:musicpi", facts: agent },
    ...(audio ? [{ id: "audio:musicpi", facts: audio }] : []),
  ],
});
const states = (results) => Object.fromEntries(results.map((result) => [result.id, result.state]));

test("results count only observations made after the save", () => {
  for (const observed of [null, "2026-11-29T17:59:58+00:00", "2026-11-29T18:00:00+00:00"]) {
    const results = setupResults(overview({ observed }), SAVED);
    assert.deepEqual(states(results), { saved: "pass", gateway: "pending", controller: "pending", agent: "skipped", audio: "skipped" });
  }
  const fresh = setupResults(overview(), SAVED);
  assert.deepEqual(states(fresh), { saved: "pass", gateway: "pass", controller: "pass", agent: "skipped", audio: "skipped" });
  assert.equal(fresh[0].detail, "Saved 5 s ago");
  assert.match(fresh[2].detail, /checked just now/);
});

test("an unreachable gateway or a silent controller is a problem, never a pass", () => {
  assert.deepEqual(states(setupResults(overview({ link: "unreachable" }), SAVED)).gateway, "fail");
  assert.deepEqual(states(setupResults(overview({ link: "unreachable" }), SAVED)).controller, "unknown");
  const silent = setupResults(overview({ link: "silent" }), SAVED);
  assert.deepEqual([states(silent).gateway, states(silent).controller], ["pass", "fail"]);
  assert.match(silent[2].detail, /does not answer/);
  assert.deepEqual(states(setupResults(overview({ link: "unknown" }), SAVED)).gateway, "pending");
});

test("agent and audio results follow the agent's reports", () => {
  const agent = { status: "ok", last_success_at: "2026-11-29T18:00:01Z", stale: false };
  const ready = setupResults(overview({ agent, audio: { reported: true, level: "ok", outputs: 3 } }), SAVED);
  assert.deepEqual([states(ready).agent, states(ready).audio], ["pass", "pass"]);
  assert.equal(ready[4].detail, "Sound card and 3 outputs reported ready.");
  assert.equal(states(setupResults(overview({ agent: { ...agent, stale: true }, audio: { reported: true, level: "ok", outputs: 3 } }), SAVED)).agent, "unknown");
  assert.equal(states(setupResults(overview({ agent, audio: { reported: false, level: "unknown", outputs: 3 } }), SAVED)).audio, "unknown");
  // Starting stations: short of "ok" right after the save is waiting; after the settling time a problem.
  for (const level of ["warning", "problem", "unknown"]) {
    const starting = setupResults(overview({ agent, audio: { reported: true, level, outputs: 3 } }), SAVED);
    assert.equal(states(starting).audio, "pending", level);
    assert.equal(starting[4].detail, "The outputs are starting; checking again.");
    const later = setupResults(overview({ agent, audio: { reported: true, level, outputs: 3 }, generated: "2026-11-29T18:01:01+00:00" }), SAVED);
    assert.equal(states(later).audio, "fail", level);
  }
  const down = setupResults(overview({ agent: { status: "unavailable", last_success_at: null }, audio: { reported: false, level: "problem" } }), SAVED);
  assert.deepEqual([states(down).agent, states(down).audio], ["fail", "unknown"]);
});

test("without the Pi's status only the save is known; no result claims sound", () => {
  assert.deepEqual(states(setupResults(null, SAVED)), { saved: "pass", gateway: "unknown", controller: "unknown", agent: "unknown", audio: "unknown" });
  assert.deepEqual(Object.keys(RESULT_STATES), ["pass", "fail", "pending", "unknown", "skipped", "info"]);
  const all = [setupResults(overview(), SAVED), setupResults(null, SAVED)].flat().map((result) => result.detail).join(" ");
  assert.doesNotMatch(all, /audible|playing|verified/i);
});


// Radio stations at the first start.
const { stationOutputs, stationsUnreachable, stationFavorites, stationOperation, stationReviewLines, stationResult } = require("../web/static/config_setup.js");
const CONFIG = "a".repeat(64), CONTROL = "b".repeat(64);
const playback = (overrides = {}) => ({ agents: [{
  agent_id: "musicpi", status: "ok",
  write_operations: ["play", "stop", "select_favorite", "set_tunein_station"],
  snapshot: {
    config_revision: CONFIG,
    favorites: { stations: [{ key: "radio886", name: "Radio 88.6" }, { key: "tunein:s8235", name: "ORF Radio FM4" }] },
    outputs: [
      { id: "stereo_front", label: "Stereo Front", control_revision: CONTROL, selection: { key: null } },
      { id: "stereo_rear", label: "Stereo Rear", control_revision: CONTROL, selection: { key: "tunein:s8007", station_name: "ORF Hitradio OE3" } },
    ],
  },
  ...overrides }] });

test("the outputs and favorites the setup offers", () => {
  const outputs = stationOutputs(playback());
  assert.deepEqual(outputs.map((item) => [item.output_id, item.label, item.current?.name || null]),
    [["stereo_front", "Stereo Front", null], ["stereo_rear", "Stereo Rear", "ORF Hitradio OE3"]]);
  assert.deepEqual(stationFavorites(playback(), "musicpi").map((item) => item.key), ["radio886", "tunein:s8235"]);
  assert.deepEqual(stationOutputs(playback({ status: "unavailable" })), [], "an unavailable agent offers nothing");
  assert.deepEqual(stationOutputs(playback({ write_operations: ["play"] })), [], "without control nothing either");
  assert.deepEqual(stationOutputs(null), []);
});

test("the stations step asks again while outputs may still appear", () => {
  // rc.2 acceptance (2026-12-02): one failed poll as the step opened showed "No playback outputs" for good.
  assert.equal(stationsUnreachable(playback()), false);
  assert.equal(stationsUnreachable(playback({ status: "unavailable" })), true, "an agent that did not answer");
  assert.equal(stationsUnreachable(playback({ snapshot: null })), true, "an agent without a snapshot yet");
  assert.equal(stationsUnreachable(null), true, "the playback state could not be read");
  assert.equal(stationsUnreachable({ agents: [] }), false, "no agent configured: nothing will appear");
  assert.match(setupStepText("stations", { playbackOutputs: 0, playbackUnreachable: true }).join(" "), /cannot be reached right now; trying again/);
  assert.match(setupStepText("stations", { playbackOutputs: 0, playbackUnreachable: false }).join(" "), /No playback outputs are connected yet/);
});

test("each choice becomes exactly one operation with the current revisions, or none", () => {
  const [front, rear] = stationOutputs(playback());
  const favorite = stationOperation(playback(), front, { kind: "favorite", key: "radio886", name: "Radio 88.6" }, "k1");
  assert.equal(favorite.path, "/api/playback/agents/musicpi/outputs/stereo_front/operations");
  assert.deepEqual(favorite.body, { action: "select_favorite", key: "radio886", expected_config_revision: CONFIG,
    expected_control_revision: CONTROL, idempotency_key: "k1" });
  const tunein = stationOperation(playback(), front, { kind: "tunein", id: "s1234", name: "Some FM" }, "k2");
  assert.deepEqual([tunein.body.action, tunein.body.station_id, tunein.body.station_name], ["set_tunein_station", "s1234", "Some FM"]);
  assert.equal(stationOperation(playback(), rear, { kind: "none" }, "k3").body.action, "stop");
  assert.equal(stationOperation(playback(), front, { kind: "none" }, "k4"), null, "nothing plays: nothing to stop");
  assert.equal(stationOperation(playback(), rear, { kind: "keep" }, "k5"), null);
  assert.equal(stationOperation(playback(), rear, { kind: "favorite", key: "tunein:s8007" }, "k6"), null, "already playing it");
  assert.equal(stationOperation(playback(), front, undefined, "k7"), null, "no choice: nothing");
});

test("review and result of the stations, never claiming sound", () => {
  const outputs = stationOutputs(playback());
  const chosen = { outputs, skipped: false, choices: { "musicpi/stereo_front": { kind: "favorite", key: "radio886", name: "Radio 88.6" } } };
  assert.deepEqual(stationReviewLines(chosen), ["Stereo Front: Radio 88.6", "Stereo Rear: keeps ORF Hitradio OE3"]);
  assert.deepEqual(stationReviewLines({ ...chosen, skipped: true }), ["Skipped: choose them later on the Playback page."]);
  assert.deepEqual(stationReviewLines({ outputs: [], choices: {} }), ["No playback outputs: nothing to choose."]);
  assert.equal(stationResult({ ...chosen, skipped: true }, {}).state, "skipped");
  assert.equal(stationResult(chosen, {}).detail, "Nothing to change.");
  const pending = stationResult(chosen, { a: { label: "Stereo Front", text: "Radio 88.6", status: "queued" } });
  assert.equal(pending.state, "pending");
  const done = stationResult(chosen, { a: { label: "Stereo Front", text: "Radio 88.6", status: "applied" } });
  assert.deepEqual([done.state, done.detail], ["pass", "Stereo Front: Radio 88.6 selected."]);
  const failed = stationResult(chosen, { a: { label: "Stereo Front", text: "Radio 88.6", status: "error", message: "refused (409)" } });
  assert.equal(failed.state, "fail");
  assert.match(failed.detail, /Stereo Front: refused \(409\)\. Choose them on the Playback page\./);
  assert.doesNotMatch(JSON.stringify([done, pending, failed]), /audible|playing/i);
});

test("the control revision of an output in a snapshot", () => {
  const { controlRevision } = require("../web/static/config_setup.js");
  const [front] = stationOutputs(playback());
  assert.equal(controlRevision(playback(), front), CONTROL);
  assert.equal(controlRevision(null, front), null);
  assert.equal(controlRevision(playback(), { agent_id: "other", output_id: "stereo_front" }), null);
});

test("revisiting with only names or stations changed never leaves the impact empty", () => {
  const baseline = { firstSetup: false, fields, zones: [zone(1, "Kitchen")], sources: [source(1, "Radio")] };
  const renamed = setupReview(model({ zones: [zone(1, "Kitchen and dining")], sources: [source(1, "Radio")], dirty: true }), baseline);
  assert.deepEqual(renamed.impact, ["Saves the changes above; nothing is removed and the connection stays as it is."]);
  const outputs = stationOutputs(playback());
  const stations = { outputs, skipped: false, choices: {
    "musicpi/stereo_front": { kind: "favorite", key: "radio886", name: "Radio 88.6" },
    "musicpi/stereo_rear": { kind: "keep" } } };
  const withStations = setupReview(model({ zones: baseline.zones, sources: baseline.sources, dirty: false, stations }), baseline);
  assert.deepEqual(withStations.impact, ["No changes: the saved configuration stays as it is.",
    "After saving, the chosen stations start on Stereo Front."]);
  assert.equal(setupReview(model({ stations: { ...stations, skipped: true } }), { firstSetup: true }).impact.length, 1,
    "skipped stations start nothing");
});

test("the setup names what a shutdown stops and when the power may be unplugged", () => {
  const { SETUP_SHUTDOWN_TEXT } = require("../web/static/config_setup.js");
  assert.match(SETUP_SHUTDOWN_TEXT.confirm, /Playback and this page stop/);
  assert.match(SETUP_SHUTDOWN_TEXT.confirm, /unplugged and plugged in again/);
  assert.match(SETUP_SHUTDOWN_TEXT.done, /green light .* stopped flickering/);
});

test("once a password exists, a guest signs in before the setup shuts the Pi down", () => {
  const { setupShutdownNeedsLogin } = require("../web/static/config_setup.js");
  assert.equal(setupShutdownNeedsLogin({ known: true, configured: false, elevated: false }), false, "no password: anyone");
  assert.equal(setupShutdownNeedsLogin({ known: true, configured: true, elevated: false }), true, "password, guest");
  assert.equal(setupShutdownNeedsLogin({ known: true, configured: true, elevated: true }), false, "administrator");
  assert.equal(setupShutdownNeedsLogin(null), false, "unknown state: the server decides");
});
