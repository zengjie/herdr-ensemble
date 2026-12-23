// The checks left for the user (E-165): each has what to open, what to do, a pass, and two buttons that run
// `ens unverified ... --user`; suggestions never count as waiting for the user.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../herdr-mod/mods/ensemble/main.js"), "utf8")
  .replace(/^import .*;$/gm, "").replace("export default class", "class");

const clicks = new Map(), labels = [], pending = [];
function element() {
  let id;
  const el = new Proxy({}, { get: (_, method) => (...args) => {
    if (method === "when" && args[0]) args[1](el);
    if (method === "id") id = args[0];
    if (method === "on_click") clicks.set(id, args[0]);
    if (method === "child" && typeof args[0] === "string") labels.push(args[0]);
    return el;
  } });
  return el;
}
const cx = { notify() {}, spawn(fn) { pending.push(fn(cx)); }, timer: { after() {} } };
const Board = vm.runInNewContext(source + "\nEnsembleBoard", {
  Date, View: class {}, checking: () => false, props: () => ({}), div: element, svg: element, v_flex: element, h_flex: element,
  Input: { new: element }, TextView: { markdown: element }, exec: async () => ({ code: 0 }),
});

async function test() {
  for (const lang of ["zh", "en"]) {
    const b = new Board();
    const root = process.argv[2];
    b.resetFor(root + "/demo");
    const runs = [];
    let value = "";
    Object.assign(b, {
      root, meta: { lang }, history: { questions: new Map(), lastBy: new Map() }, members: {},
      pendingChecks: {}, checkError: {}, problemFor: null, checkNoneArmed: false, verifyOpen: true,
      deliverable: { where: "https://example.com/app", open: "open https://example.com/app on a phone", state: "2.3" },
      unverified: [
        { id: "U-1", task: "E-1", owner: "user", item: "real iPhone", reason: "x", at: "2026-12-19 00:00:00",
          check: { open: "", do: "play level 1 in Safari", pass: "no stutter" } },
        { id: "U-2", task: "E-1", owner: "user", item: "settings page", reason: "look at the settings page", at: "2026-12-19 00:00:00" },
        { id: "U-3", task: "E-1", owner: "E-4", item: "server", reason: "sent to E-4" }],
      suggestions: [{ id: "U-4", task: "E-1", owner: "later", item: "ads", reason: "run ads once the art is chosen" }],
      reload: async () => {}, runCard: async (dir, args) => { runs.push(args); return null; },
      problemInputs: { [lang]: { set_value: (t) => { value = t; }, value: () => value } },
    });
    b.useLang();
    const draw = () => { clicks.clear(); labels.length = 0; b.attentionView({}, false); };
    draw();
    // one line for the two checks; the item sent to a task and the suggestion are not waiting for the user
    assert.equal(b.youItems().length, 1);
    assert.ok(labels.some((s) => /^2 /.test(s)), labels.join("|"));
    const text = labels.join("|");
    assert.ok(text.includes("play level 1 in Safari") && text.includes("no stutter"), text);
    // no open of its own: the deliverable says what to open; no pass written: says so
    assert.ok(text.includes("open https://example.com/app on a phone"), text);
    assert.ok(clicks.has("check-ok-U-1") && clicks.has("check-bad-U-2") && clicks.has("check-none"));
    // looked, fine
    clicks.get("check-ok-U-1")({}, cx);
    await Promise.all(pending.splice(0));
    assert.equal(JSON.stringify(runs.pop()), JSON.stringify(["unverified", "--user", "-e", "demo", "--", "U-1"]));
    // something is wrong: a text field, then the words go with --problem=
    draw();
    clicks.get("check-bad-U-2")({}, cx);
    assert.equal(b.problemFor, "U-2");
    draw();
    assert.ok(clicks.has("problem-send-U-2") && clicks.has("problem-cancel-U-2"));
    b.sendCheck("U-2", "problem", "-the button is cut off", cx);
    assert.equal(b.problemFor, null);
    await Promise.all(pending.splice(0));
    assert.equal(JSON.stringify(runs.pop()), JSON.stringify(["unverified", "--user", "-e", "demo", "--problem=-the button is cut off", "--", "U-2"]));
    // the items are still in the file after the command: the board says it was not recorded
    assert.ok(b.checkError["U-2"]);
    assert.equal(b.problemFor, "U-2");
    // none of these need checking: two clicks
    draw();
    clicks.get("check-none")({}, cx);
    assert.equal(b.checkNoneArmed, true);
    assert.equal(runs.length, 0);
    draw();
    clicks.get("check-none")({}, cx);
    await Promise.all(pending.splice(0));
    assert.equal(JSON.stringify(runs.pop()), JSON.stringify(["unverified", "--all", "--user", "-e", "demo"]));
    // once the file has no check left, the line goes away
    b.unverified = b.unverified.filter((x) => x.owner !== "user");
    b.checkError = {};
    assert.equal(b.youItems().length, 0);
  }
}
test().catch((err) => { console.error(err); process.exitCode = 1; });
