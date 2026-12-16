// 看板 tab 按 Space 找合奏：用 node 的 vm 载入 main.js，把 Herdr 的实时数据换成固定的几组。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../herdr-mod/mods/ensemble/main.js"), "utf8")
  .replace(/^import .*;$/gm, "").replace("export default class", "class");

const H = { props: {}, spaces: [], panes: [], agents: [], runs: [] };
const store = {};
const element = () => new Proxy({}, { get: () => () => element() });
const Board = vm.runInNewContext(source + "\nEnsembleBoard", {
  View: class {}, div: element, svg: element, image: element, v_flex: element, h_flex: element,
  checking: () => true, props: () => H.props, spaces: () => H.spaces, panes: () => H.panes, agents: () => H.agents,
  terminals: () => [], run: (c, a) => H.runs.push([c, a]), shared: () => ({}), setShared() {},
  localStorage: { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = String(v); } },
});

const b = Object.create(Board.prototype);
Object.assign(b, { root: "/st", dir: null, voiceMap: {}, seen: new Set(), inputs: {}, envLang: "zh" });
H.spaces = [{ id: "spcA", folder: "/w/a", active: true, tabs: [{ id: "tb1", name: "合奏" }, { id: "tb2", name: "x" }] },
            { id: "spcB", folder: "/w/b", active: false, tabs: [{ id: "tb3", name: "Ensemble" }] }];
H.panes = [{ tab: "tb1", mod: "ensemble" }, { tab: "tb3", mod: "ensemble" }, { tab: "tb2", terminal: "t9" }];
H.agents = [{ address: "t9", space: "spcA" }];

H.props = { space: "spcA" };
b.cands = [{ dir: "/st/new-b", meta: { space: "spcB" } }, { dir: "/st/new-a", meta: { space: "spcA" } },
           { dir: "/st/old-a", meta: { space: "spcA" } }];
assert.equal(b.chooseDir(), "/st/new-a", "the newest open ensemble of its own space");
assert.equal(b.extra, 1, "the other open one in the space is counted");
b.cands = [{ dir: "/st/by-conductor", meta: { cwd: "/elsewhere" }, conductor: "t9" },
           { dir: "/st/by-folder", meta: { cwd: "/w/a" }, conductor: null }];
assert.equal(b.chooseDir(), "/st/by-conductor", "an old ensemble is found by its conductor terminal's space");
b.cands = [{ dir: "/st/by-folder", meta: { cwd: "/w/a" }, conductor: null }];
assert.equal(b.chooseDir(), "/st/by-folder", "then by folder");
b.cands = [{ dir: "/st/new-b", meta: { space: "spcB" } }];
b.dir = "/st/ended-a";
assert.equal(b.chooseDir(), "/st/ended-a", "an ended ensemble stays on screen until the space opens another");
b.dir = null;
assert.equal(b.chooseDir(), null, "a space without ensembles shows none");

b.resetFor("/st/new-a");
assert.equal(store["space:spcA"], "new-a", "the space tab remembers what it shows");
assert.equal(b.rememberedFor("spcA"), "new-a");
assert.equal(b.boardId(), "new-a", "commands and the shared view use the shown ensemble's id");
H.props = { ensemble: "fixed" };
assert.equal(b.chooseDir(), "/st/fixed");
assert.equal(b.boardId(), "fixed", "a tab for one fixed ensemble still works");

H.props = {};
b.cands = [{ dir: "/st/new-b", meta: { space: "spcB" } }];
b.openBoardTab("new-b", "t");
const same = (x, y, m) => assert.equal(JSON.stringify(x), JSON.stringify(y), m); // vm 里的对象原型不同，按 JSON 比
same(H.runs, [["space.select", { id: "spcB" }], ["tab.select", { id: "tb3" }]], "goes to the space's tab");
H.spaces[1].tabs = [];
H.runs = [];
b.openBoardTab("new-b", "t");
assert.equal(H.runs.length, 1);
assert.equal(H.runs[0][0], "tab.new");
assert.equal(H.runs[0][1].space, "spcB");
same(H.runs[0][1].props, { space: "spcB", state_dir: "/st" }, "opens the space's tab when there is none");
console.log("ok");
