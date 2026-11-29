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
  assert.deepEqual(SETUP_STEPS.map((step) => step.id), ["welcome", "connection", "controllers", "zones", "inputs", "review"]);
});

test("each step checks only its own values", () => {
  assert.equal(validateSetupStep("welcome", model({ controllers: [] })), "");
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
