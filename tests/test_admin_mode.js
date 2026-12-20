// Administrator mode (web/static/admin.js): the pure view model and the page wiring.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const root = path.join(__dirname, "..");
const source = fs.readFileSync(path.join(root, "web/static/admin.js"), "utf8");
const context = {};
vm.createContext(context);
vm.runInContext(source, context);  // no document here, so nothing starts

test("countdown text", () => {
  assert.equal(context.adminCountdown(872), "14:32");
  assert.equal(context.adminCountdown(59.9), "00:59");
  assert.equal(context.adminCountdown(-5), "00:00");
  assert.equal(context.adminCountdown("junk"), "00:00");
});

test("view model for guest, elevated and the last minute", () => {
  const guest = context.adminView({ configured: true, authenticated: false }, 0);
  assert.equal(guest.elevated, false);
  assert.equal(guest.configured, true);
  assert.equal(guest.menuLabel, "Sign in as administrator");
  const elevated = context.adminView({ configured: true, authenticated: true }, 872);
  assert.equal(elevated.elevated, true);
  assert.equal(elevated.low, false);
  assert.equal(elevated.countdown, "14:32");
  assert.equal(elevated.menuLabel, "Exit admin mode");
  const low = context.adminView({ configured: true, authenticated: true }, 42);
  assert.equal(low.low, true, "the last minute turns the strip orange and offers Extend");
  const unconfigured = context.adminView({ configured: false, authenticated: false }, 0);
  assert.equal(unconfigured.configured, false, "no button where no administrator login exists");
  assert.equal(context.adminView(null, 0).elevated, false);
  assert.equal(context.adminView({ configured: false, authenticated: true }, 900).elevated, false);
});

test("every page loads the administrator mode after the API helper", () => {
  for (const page of ["index", "playback", "config", "status"]) {
    const html = fs.readFileSync(path.join(root, "web/static", `${page}.html`), "utf8");
    const api = html.indexOf('src="/static/api.js"');
    const admin = html.indexOf('src="/static/admin.js"');
    assert.ok(admin > api && api >= 0, `${page}.html loads admin.js`);
    assert.match(html, /class="system-panel[^"]*"|class="panel system-panel"/, `${page}.html has the header admin.js extends`);
    assert.match(html, /class="page-navigation"/);
  }
});

test("session data never reaches innerHTML", () => {
  const writes = [...source.matchAll(/\.innerHTML\s*=\s*([^;]+);/g)].map((match) => match[1].trim());
  assert.deepEqual(writes, ["svg"], "only the fixed icons from this file");
  assert.match(source, /function adminIcon\(element, svg\)/);
  for (const call of source.matchAll(/adminIcon\([^,]+,\s*([^)]+)\)/g)) {
    assert.match(call[1], /SHIELD_SVG|LOCK_SVG|KEY_SVG|svg/, call[0]);
  }
});

test("phones show no frame, computers and tablets do", () => {
  const phone = (device) => context.isPhone(device);
  assert.equal(phone({ coarse: false, screenWidth: 1920, screenHeight: 1080 }), false, "desktop");
  assert.equal(phone({ coarse: true, screenWidth: 1024, screenHeight: 1366 }), false, "tablet");
  assert.equal(phone({ coarse: false, screenWidth: 402, screenHeight: 874 }), false, "a narrow desktop window is no phone");
  assert.equal(phone({ coarse: true, screenWidth: 402, screenHeight: 874 }), true, "iPhone");
  assert.equal(phone({ coarse: true, screenWidth: 874, screenHeight: 402 }), true, "iPhone in landscape");
  assert.equal(phone({ coarse: true, screenWidth: 412, screenHeight: 915 }), true, "Android phone");
});

test("keyboard inset: what the keyboard covers of the page's bottom", () => {
  const inset = (view) => context.keyboardInset(view);
  assert.equal(inset({ layoutHeight: 714, viewportHeight: 714, viewportTop: 0 }), 0, "no keyboard");
  assert.equal(inset({ layoutHeight: 714, viewportHeight: 400, viewportTop: 0 }), 314, "Safari: keyboard over the page");
  assert.equal(inset({ layoutHeight: 714, viewportHeight: 400, viewportTop: 120 }), 194, "Safari scrolled the visual viewport up");
  assert.equal(inset({ layoutHeight: 400, viewportHeight: 400, viewportTop: 0 }), 0, "a browser that shrinks the page");
  assert.equal(inset({ layoutHeight: 714, viewportHeight: 713.5, viewportTop: 0 }), 0, "rounding is no keyboard");
});

test("phone sheet: lifted above the keyboard, no auto-zoom into fields", () => {
  const css = fs.readFileSync(path.join(root, "web/static/styles.css"), "utf8");
  assert.match(css, /margin: auto 0 var\(--keyboard-inset, 0px\);/);
  assert.match(css, /max-height: calc\(var\(--visible-height, 100dvh\) - 0\.5rem\);/);
  assert.match(css, /@media \(pointer: coarse\) \{\s*input:not\(\[type="checkbox"\]\)[^{]*select,\s*textarea \{\s*font-size: max\(1rem, 1em\) !important;/);
});

test("the frame is hidden on phones and only there", () => {
  const css = fs.readFileSync(path.join(root, "web/static/styles.css"), "utf8");
  assert.match(css, /\.admin-phone \.admin-frame \{\s*display: none;/);
  assert.doesNotMatch(css, /--frame-(top|bottom)-radius/, "no corner variables left");
});
