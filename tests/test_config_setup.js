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
  assert.deepEqual(SETUP_STEPS.map((step) => step.id), ["welcome", "password", "connection", "controllers", "zones", "inputs", "review"]);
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
const overview = ({ link = "responding", observed = "2026-11-29T18:00:03+00:00", agent = { status: "not_configured" }, audio } = {}) => ({
  generated_at: "2026-11-29T18:00:05+00:00",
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
  assert.equal(states(setupResults(overview({ agent, audio: { reported: true, level: "warning", outputs: 3 } }), SAVED)).audio, "fail");
  const down = setupResults(overview({ agent: { status: "unavailable", last_success_at: null }, audio: { reported: false, level: "problem" } }), SAVED);
  assert.deepEqual([states(down).agent, states(down).audio], ["fail", "unknown"]);
});

test("without the Pi's status only the save is known; no result claims sound", () => {
  assert.deepEqual(states(setupResults(null, SAVED)), { saved: "pass", gateway: "unknown", controller: "unknown", agent: "unknown", audio: "unknown" });
  assert.deepEqual(Object.keys(RESULT_STATES), ["pass", "fail", "pending", "unknown", "skipped"]);
  const all = [setupResults(overview(), SAVED), setupResults(null, SAVED)].flat().map((result) => result.detail).join(" ");
  assert.doesNotMatch(all, /audible|playing|verified/i);
});
