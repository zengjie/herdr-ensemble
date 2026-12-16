// 开始页和命令面板入口：开场传给 pane.split 的参数、去 Space 的合奏 tab、新合奏出现后换成概览。用 node 的 vm 载入 main.js。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../herdr-mod/mods/ensemble/main.js"), "utf8")
  .replace(/^import .*;$/gm, "").replace("export default class", "class");

const ran = [];
let spaceList = [], paneList = [], currentProps = { space: "spcA" };
const element = () => new Proxy({}, { get: () => () => element() });
const Board = vm.runInNewContext(source + "\nEnsembleBoard", {
  Date, View: class {}, div: element, svg: element, image: element, v_flex: element, h_flex: element,
  checking: () => false, props: () => currentProps, spaces: () => spaceList, panes: () => paneList, agents: () => [], terminals: () => [],
  run(name, args) { ran.push([name, args]); }, shared: () => ({}), setShared() {}, theme: () => ({}),
  localStorage: { getItem: () => null, setItem() {} },
});
const goal = { text: "", value() { return this.text; }, set_value(v) { this.text = v; } };
const b = Object.create(Board.prototype);
Object.assign(b, { root: "/st", dir: null, envLang: "zh", meta: null, members: {}, tasks: [], posts: [], cands: [],
  goalInputs: { zh: goal, en: goal }, startChoice: { agent: "codex", model: "gpt-5.5", effort: "high", team: "conductor" } });
b.useLang();
const cx = { notify() {}, spawn() {} };

spaceList = [{ id: "spcA", folder: "/work/game", active: true, tabs: [{ id: "tab1", name: "合奏" }, { id: "tab2", name: "shell" }] }];
paneList = [{ pane: "p1", mod: "ensemble", tab: "tab1" }, { pane: "p2", terminal: "t9", tab: "tab2" }];

// 没写目标：不开终端，框下面一行说先写下来
b.startEnsemble(cx);
assert.equal(ran.length, 0);
assert.equal(b.startError, "先写下想做成什么。");

// 写了目标：在看板面板右边开终端，里面运行 ens conduct，带上选择器的值和 Space 的目录
goal.text = "  让冰面滑行更好控制 \n";
b.startEnsemble(cx);
assert.equal(ran.length, 1);
const [name, args] = ran[0];
assert.equal(name, "pane.split");
assert.equal(args.direction, "right");
assert.equal(args.pane, "p1");
assert.equal(JSON.stringify(args.argv.slice(3)), JSON.stringify(["sh", "/st", "conduct", "--agent", "codex", "--model", "gpt-5.5",
  "--effort", "high", "--team", "conductor", "--cwd", "/work/game", "--", "让冰面滑行更好控制"]));
assert.ok(b.starting && b.startError === null);
// 开场中再点一次不会再开一个终端
b.startEnsemble(cx);
assert.equal(ran.length, 1);

// 新合奏出现在这个 Space：开始页换成概览，输入框清空
b.listCandidates = async () => [{ dir: "/st/1217-0400-abcd", meta: { space: "spcA", created: "2026-12-17 04:00:00" }, conductor: null }];
b.resetFor = function (dir) { this.dir = dir; };
(async () => {
  await b.reload().catch(() => {});
  assert.equal(b.dir, "/st/1217-0400-abcd");
  assert.equal(b.starting, null);
  assert.equal(goal.text, "");

  // 这个 tab 的看板面板找不到时说明原因
  b.dir = null; b.starting = null; goal.text = "再来一场"; ran.length = 0;
  paneList = [];
  b.startEnsemble(cx);
  assert.equal(ran.length, 0);
  assert.equal(b.startError, "找不到这个 tab 的看板面板，没法在旁边开终端。");

  // 命令面板入口：当前 Space 有合奏 tab 就切过去，没有就在这个 Space 开一个
  paneList = [{ pane: "p1", mod: "ensemble", tab: "tab1" }];
  ran.length = 0;
  b.openSpaceTab();
  assert.equal(JSON.stringify(ran), JSON.stringify([["tab.select", { id: "tab1" }]]));
  spaceList = [{ id: "spcB", folder: "/work/other", active: true, tabs: [{ id: "tab3", name: "shell" }] }];
  ran.length = 0;
  b.openSpaceTab();
  assert.equal(JSON.stringify(ran), JSON.stringify([["tab.new", { space: "spcB", name: "合奏", mod: "ensemble", props: { space: "spcB", state_dir: "/st" }, focus: true }]]));

  // 默认团队、没选模型和强度时不传这几项
  b.startChoice = { agent: "claude", team: "default" };
  assert.equal(JSON.stringify(b.conductArgs("x", null)), JSON.stringify(["conduct", "--agent", "claude", "--team", "default", "--", "x"]));
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
