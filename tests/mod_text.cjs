// 把看板的每个画面都画一遍，收集画出来的所有文字（child 的字符串、悬停提示、markdown 正文），
// 检查里面没有 [object Object]、undefined、NaN：字符串表里一个键被同名的键覆盖、或者把对象塞进字符串时会出现。
// 用法：node mod_text.cjs <合奏状态目录> <ens settings --json 的输出文件>
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { spawn } = require("node:child_process");

const dir = process.argv[2];
const settingsJson = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const source = fs.readFileSync(path.join(__dirname, "../herdr-mod/mods/ensemble/main.js"), "utf8")
  .replace(/^import .*;$/gm, "").replace("export default class", "class");

let texts = [];
const note = (x) => { if (typeof x === "string") texts.push(x); };
const element = () => {
  const el = new Proxy({}, { get: (_, method) => (...args) => {
    if (method === "child" || method === "tooltip") note(args[0]);
    if (method === "children" && Array.isArray(args[0])) args[0].forEach(note);
    if (method === "when" && args[0]) args[1](el);
    return el;
  } });
  return el;
};
const input = () => ({ text: "", value() { return this.text; }, set_value(t) { this.text = t; }, on() {}, focus() {}, blur() {}, set_auto_grow() {} });
let props = { ensemble: path.basename(dir), state_dir: path.dirname(dir) };
const Board = vm.runInNewContext(source + "\nEnsembleBoard", {
  Date, View: class {}, div: element, svg: element, image: element, v_flex: element, h_flex: element,
  Input: { new: element }, InputState: { new: input }, Textarea: { new: element }, TextareaState: { new: input },
  ScrollHandle: { new: () => ({ content_size: () => ({ height: 0 }), scroll_to_item() {} }) },
  TextView: { markdown: (id, text) => { note(text); return element(); } },
  checking: () => false, props: () => props, theme: () => ({}),
  spaces: () => [{ id: "spcA", folder: "/work", active: true, tabs: [] }], panes: () => [], agents: () => [], terminals: () => [],
  run() {}, home: () => "/nohome", shared: () => ({}), setShared() {}, nextCommand: () => new Promise(() => {}), closeOverlay() {},
  watchFolder: () => new Promise(() => {}), window: () => ({ visible: true }),
  readTextFile: async (f) => { if (!fs.existsSync(f)) throw new Error("missing"); return fs.readFileSync(f, "utf8"); },
  exec: (cmd, args) => !/^(set -e|for d in)/.test(args[1] ?? "") ? Promise.resolve({ code: 0, stdout: "", stderr: "" }) : new Promise((done) => {
    const p = spawn(cmd, args); let out = "", err = "";
    p.stdout.on("data", (d) => out += d); p.stderr.on("data", (d) => err += d);
    p.on("close", (code) => done({ code, stdout: out, stderr: err }));
  }),
  localStorage: { getItem: () => null, setItem() {} },
});

const bad = /\[object Object\]|\bundefined\b|\bNaN\b/;
function check(label, b, cx) {
  texts = [];
  b.render(cx);
  const wrong = texts.filter((x) => bad.test(x));
  assert.equal(wrong.length, 0, `${label}: ${wrong.slice(0, 3).join(" | ")}`);
  return texts.length;
}

(async () => {
  const b = new Board();
  const cx = { notify() {}, spawn(fn) { const r = fn(cx); return r; }, timer: { every() {}, after() {} }, sleep: () => new Promise(() => {}), stop_propagation() {} };
  b.init({}, cx);
  for (let i = 0; i < 100 && !b.history; i++) await new Promise((r) => setTimeout(r, 20));
  assert.ok(b.history && b.meta, "the board read the ensemble");
  const members = Object.keys(b.members).filter((n) => n !== "conductor");
  const views = [
    ["overview", () => {}],
    ["overview, everything open", () => { b.saidOpen = true; b.taskListOpen = true; b.shiftMenu = true; b.showLeft = true; }],
    ["activity", () => { b.tab = "feed"; b.feedAll = false; }],
    ["activity, all posts", () => { b.tab = "feed"; b.feedAll = true; }],
    ...members.flatMap((n) => [[`detail ${n}`, () => { b.tab = "overview"; b.detail = n; b.detailPage = "brief"; }],
      [`history ${n}`, () => { b.detail = n; b.detailPage = "history"; }]]),
    ["settings", () => { b.detail = null; b.settingsOpen = true; b.settingsLayer = "ensemble"; b.settingsData = { ensemble: settingsJson, default: settingsJson }; }],
    ["settings, advanced", () => { b.advOpen = true; b.pickRole = "build"; }],
  ];
  for (const narrow of [420, 990]) {
    b.size = { width: narrow, height: 900 };
    for (const [label, set] of views) { set(); assert.ok(check(`${label} at ${narrow}`, b, cx) > 0); }
    b.settingsOpen = false; b.advOpen = false; b.pickRole = null;
  }
  // 「上次标记后」那一行（12-17 截图里的「从 [object Object] 起」）
  texts = [];
  b.changesView({}, { done: 1, accept: 1, return: 0, scope: 0, questions: 1, first: 8, end: 24 });
  assert.ok(!texts.some((x) => bad.test(x)) && texts.some((x) => x.includes("1")), texts.join(" | "));
  // 开始页：Space 的 tab，这个 Space 没有进行中的合奏
  props = { space: "spcA", state_dir: path.dirname(dir) };
  b.dir = null; b.meta = null; b.startData = { start: settingsJson.start, choices: settingsJson.choices }; b.startChoice = { ...settingsJson.start };
  b.allEnsembles = [{ dir, meta: { ...JSON.parse(fs.readFileSync(path.join(dir, "ensemble.json"), "utf8")), space: "spcA", ended: true } }];
  for (const pick of [null, "conductor", "team"]) { b.startPick = pick; check(`start screen ${pick}`, b, cx); }
  console.log("ok");
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
