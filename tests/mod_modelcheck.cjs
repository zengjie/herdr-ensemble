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
  agents: () => [], terminals: () => [], Input: { new: element }, TextView: { markdown: element }, exec: async () => ({ code: 0 }),
});

async function test() {
  const root = process.argv[2], data = JSON.parse(fs.readFileSync(path.join(root, "model-check.json"), "utf8"));
  for (const lang of ["zh", "en"]) {
    const b = new Board();
    b.resetFor(root + "/demo");
    Object.assign(b, { root, meta: { lang }, history: { questions: new Map(), lastBy: new Map() },
      members: { conductor: { terminal: "t1" }, gates: { terminal: "t2" }, gone: { terminal: "t3", dismissed: true } },
      modelCheck: data, reload: async () => {} });
    b.useLang();
    const goes = [];
    b.goTerminal = (name, terminal) => goes.push([name, terminal]);
    const items = b.youItems().filter((it) => it.id === "model-failing");
    assert.equal(items.length, 1, "several agents are one line");
    const text = items[0].text;
    assert.ok(text.includes("DNS"), text);
    assert.ok(lang === "zh" ? text.includes("指挥等 2 位") : /conductor/i.test(text) && text.includes("1 more"), text);
    items[0].act();
    assert.deepEqual(goes, [["conductor", "t1"]]);
    b.modelCheck = { failing: [] };
    assert.equal(b.youItems().filter((it) => it.id === "model-failing").length, 0);
  }
}
test().catch((e) => { console.error(e); process.exit(1); });
