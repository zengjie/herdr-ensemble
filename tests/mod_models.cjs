// 设置面板和开始页的模型一块：模型名已带强度的程序（agy）不再选强度，选这样的模型先清强度，开场不传 --effort。用 node 的 vm 载入 main.js。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../herdr-mod/mods/ensemble/main.js"), "utf8")
  .replace(/^import .*;$/gm, "").replace("export default class", "class");
const element = () => new Proxy({}, { get: () => () => element() });
const Board = vm.runInNewContext(source + "\nEnsembleBoard", {
  Date, View: class {}, div: element, svg: element, image: element, v_flex: element, h_flex: element,
  checking: () => false, props: () => ({}), spaces: () => [], panes: () => [], agents: () => [], terminals: () => [],
  run() {}, shared: () => ({}), setShared() {}, theme: () => ({}), localStorage: { getItem: () => null, setItem() {} },
});
const b = Object.create(Board.prototype);
const ch = { effort_in_model: { agy: "-(none|low|medium|high|xhigh|max)$" }, efforts: { claude: ["low", "high"] } };

assert.equal(b.effortInName(ch, "agy", "gemini-4-neon-high"), "high");
assert.equal(b.effortInName(ch, "agy", "claude-opus-5-5-low"), "low");
assert.equal(b.effortInName(ch, "agy", "gemini-pro-orchestrator"), null);
assert.equal(b.effortInName(ch, "agy", undefined), null);
assert.equal(b.effortInName(ch, "claude", "opus-high"), null, "only programs that name an effort in the model");

// 选带强度的模型：原来有强度就先清掉，再写模型；不带强度的模型和程序默认不动强度
const calls = [];
b.runSetting = (_cx, list) => calls.push(list);
b.setRoleModel(null, "build", "agy", { effort: { value: "high" } }, "gemini-4-neon-low", ch);
b.setRoleModel(null, "build", "agy", {}, "gemini-4-neon-low", ch);
b.setRoleModel(null, "build", "agy", { effort: { value: "high" } }, "gemini-pro-orchestrator", ch);
b.setRoleModel(null, "build", "agy", { effort: { value: "high" } }, undefined, ch);
assert.deepEqual(JSON.parse(JSON.stringify(calls)), [
  [["reset", "team.build.effort"], ["set", "team.build.model", "gemini-4-neon-low"]],
  [["set", "team.build.model", "gemini-4-neon-low"]],
  [["set", "team.build.model", "gemini-pro-orchestrator"]],
  [["reset", "team.build.model"]],
]);

// 开场：模型名带强度时不传 --effort
b.startData = { choices: ch };
b.startChoice = { agent: "agy", model: "gemini-4-neon-high", effort: "high", team: "default" };
assert.ok(!b.conductArgs("x", null).includes("--effort"));
b.startChoice = { agent: "claude", model: "opus", effort: "high", team: "default" };
assert.ok(b.conductArgs("x", null).includes("--effort"));
console.log("ok");
