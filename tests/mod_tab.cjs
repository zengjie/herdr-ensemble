// 运行中的 tab：动态里哪些帖子折成一行、折叠行写什么、指挥一行写第几班。用 node 的 vm 载入 main.js。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../herdr-mod/mods/ensemble/main.js"), "utf8")
  .replace(/^import .*;$/gm, "").replace("export default class", "class");

let labels = [];
const element = () => {
  const el = new Proxy({}, { get: (_, method) => (...args) => {
    if (method === "when" && args[0]) args[1](el);
    if (method === "child" && typeof args[0] === "string") labels.push(args[0]);
    return el;
  } });
  return el;
};
let paneList = [], termList = [];
const ran = [];
const now = new Date(2026, 11, 17, 11, 0, 0).getTime();
Date.now = () => now;
const Board = vm.runInNewContext(source + "\nEnsembleBoard", {
  Date, View: class {}, div: element, svg: element, image: element, v_flex: element, h_flex: element,
  checking: () => true, props: () => ({}), spaces: () => [], panes: () => paneList, agents: () => [], terminals: () => termList,
  run(name, args) { ran.push([name, args]); }, shared: () => ({}), setShared() {}, theme: () => ({}),
  localStorage: { getItem: () => null, setItem() {} },
});
const b = Object.create(Board.prototype);
Object.assign(b, { root: "/st", dir: "/st/x", envLang: "zh", meta: null, members: {}, tasks: [], posts: [] });
b.useLang();

const post = (seq, agent, text, extra = {}) => ({ seq, agent, text, time: `2026-12-17 10:${String(seq).padStart(2, "0")}:00`, mentions: [], ...extra });
const cases = [
  [post(1, "conductor", "@jump 新任务", { kind: "brief", mentions: ["jump"] }), "members"],
  [post(2, "jump", "@conductor [done] 做完了", { mentions: ["conductor"] }), "members"],
  [post(3, "conductor", "[accepted] E-1", { kind: "accept" }), "accepted"],
  [post(4, "场记", "@conductor 大家都停下了", { mentions: ["conductor"] }), "scribe"],
  [post(5, "conductor", "jump 已离场", { kind: "dismiss" }), "left"],
  [post(6, "场记", "指挥换班：第 1 班交给第 2 班", { kind: "conductor_shift" }), "shift"],
  [post(7, "conductor", "问你：用 4 帧还是 6 帧？", { kind: "question", q: "Q-1" }), null],
  [post(8, "user", "4 帧", { kind: "answer", q: "Q-1" }), null],
  [post(9, "conductor", "跳跃已合入，下一步只剩落地硬直"), null],
  [post(10, "camera", "@conductor [blocked] 要不要立刻反向？", { mentions: ["conductor"] }), null],
  [post(11, "conductor", "@jump [returned] 再限制一下下落速度", { kind: "return", mentions: ["jump"] }), null],
];
for (const [p, want] of cases) assert.equal(b.foldKind(p), want, `#${p.seq} ${p.text}`);

const run = cases.filter(([, k]) => k).map(([p, k]) => [p, k]);
labels = [];
b.foldRowView({}, run);
assert.ok(labels.includes("成员之间 2 条帖子 · 验收了 1 个任务 · 场记提醒 1 条 · 离场 1 位 · 指挥换班 1 次"), labels.join(" | "));
assert.ok(labels.includes("10:01 到 10:06"));

b.meta = { conductor_shift: 3, conductor_since: "2026-12-17 09:00:00", created: "2026-12-17 08:00:00" };
b.members = { conductor: { terminal: "t1", conductor_program: "claude-code", model: "opus-5.5" } };
b.stateOf = () => "working";
labels = [];
b.conductorLine({});
// 指挥一行写状态的字、程序和模型、第几班；状态点之外有能读的字
assert.ok(labels.includes("工作中") && labels.includes("claude · opus-5.5 · 第 3 班 · 从 09:00 起") && labels.includes("换班 ▾"), labels.join(" | "));
b.meta = { conductor_shift: 2, conductor_since: "2026-12-17 10:58:00" };
labels = [];
b.conductorLine({});
assert.ok(labels.includes("claude · opus-5.5 · 第 2 班，刚接班"), labels.join(" | "));
b.meta = { created: "2026-12-17 08:00:00" };
labels = [];
b.conductorLine({});
assert.ok(labels.includes("claude · opus-5.5 · 第 1 班 · 从 08:00 起"), "an ensemble from before shifts were counted is shift 1");

// 设置面板：写设置时传给 ens 的参数，恢复默认清哪些键
const calls = [];
const spawned = [];
const cx = { notify() {}, spawn(fn) { const p = fn(cx); spawned.push(p); return p; } };
Object.assign(b, { dir: "/st/e1", root: "/st", optEditing: new Set(), optInputs: {}, size: { width: 1000, height: 700 } });
b.runEns = async (dir, args) => { calls.push(args); return { code: 0, stdout: "{}", stderr: "" }; };
b.loadSettings = () => {};
b.settingsLayer = "ensemble";
b.applySetting(cx, "team.build.agent", "codex");
b.settingsLayer = "default";
b.applySetting(cx, "option.stall_after", "240");
assert.equal(JSON.stringify(calls), JSON.stringify([
  ["settings", "set", "team.build.agent", "codex", "--user", "-e", "e1"],
  ["settings", "set", "option.stall_after", "240", "--user", "--default"]]));
// 概览目标下面：「用户说过」折成一行（条数和最近一条），点开原地列出；被新要求顶掉的旧要求不算
b.meta = { scope: { goal: "做一个小游戏", request: "做一个小游戏" } };
b.history = null;
b.said = [
  { n: 1, kind: "instruction", quote: "不改默认快捷键", at: "2026-12-17 09:00:00", by: "user" },
  { n: 2, kind: "request", quote: "先做跳跃", at: "2026-12-17 09:10:00", by: "conductor" },
  { n: 3, kind: "request", quote: "再做落地", at: "2026-12-17 09:20:00", by: "conductor" },
];
b.saidOpen = false;
labels = [];
b.goalBlock({});
assert.ok(labels.includes("用户说过") && labels.includes("在效 2 条") && labels.includes("再做落地"), labels.join(" | "));
assert.ok(!labels.includes("先做跳跃") && !labels.includes("#1 指示"), labels.join(" | "));
b.saidOpen = true;
labels = [];
b.goalBlock({});
assert.ok(labels.includes("#1 指示") && labels.includes("#3 要求") && labels.includes("不改默认快捷键"), labels.join(" | "));
b.meta = {};
labels = [];
b.goalBlock({});
assert.ok(labels.includes("用户说过"), "an ensemble without a scope still shows what the user said");
b.said = [];

// 「用户说过」里答过的问题只写用户的回答；「不做的部分」那种问题写成「同意不做：…」，不写问题原文
b.history = { questions: new Map([
  ["Q-1", { p: { q: "Q-1", text: "The conductor proposes to leave this out: art", options: ["Agree", "Decline"], left_out: "美术" },
    last: { text: "Agree", time: "2026-12-17 09:01:00" } }],
  ["Q-2", { p: { q: "Q-2", text: "用哪一种？很长的问题原文", options: ["甲：说明"] }, last: { text: "甲：说明", time: "2026-12-17 09:02:00" } }],
]) };
assert.equal(b.saidInForce().map((x) => x.text).join(" | "), "同意不做：美术 | 甲：说明");
b.history = null;
// 提问人用界面语言的称呼，成员用名字
assert.equal(b.whoName("conductor"), "指挥");
assert.equal(b.whoName("jump"), "jump");
// 回答选项拆成短名字和说明：在第一个冒号处分开；没有冒号、或冒号前太长时整句是名字
const splitOption = vm.runInNewContext(source + "\nsplitOption", { View: class {}, Date });
assert.equal(JSON.stringify(splitOption("全面巡检（推荐）：先巡检，再修复")), JSON.stringify(["全面巡检（推荐）", "先巡检，再修复"]));
assert.equal(JSON.stringify(splitOption("Fix it: then test")), JSON.stringify(["Fix it", "then test"]));
assert.equal(JSON.stringify(splitOption("没有冒号的选项")), JSON.stringify(["没有冒号的选项", ""]));
assert.equal(splitOption("长".repeat(50) + "：说明")[1], "");

// 去终端：在面板里的聚焦面板；没有面板的（成员在后台跑）用 terminal.peek 浮出来；终端不在了在看板上写一句，不调命令
termList = [{ address: "t5", state: "live" }, { address: "t6", state: "live" }];
paneList = [{ pane: "p5", terminal: "t5", tab: "tab1" }];
ran.length = 0;
b.goTerminal("jump", "t5", null);
b.goTerminal("camera", "t6", null);
assert.equal(JSON.stringify(ran), JSON.stringify([["pane.focus", { terminal: "t5" }], ["terminal.peek", { terminal: "t6" }]]));
ran.length = 0;
b.goTerminal("old", "t9", null);
assert.equal(ran.length, 0);
assert.equal(b.termNote.text, "old 的终端已经不在了，没法打开");
b.goTerminal("conductor", null, null);
assert.equal(b.termNote.text, "指挥 的终端已经不在了，没法打开");
b.termNote = null;
termList = []; paneList = [];

calls.length = 0;
b.settingsLayer = "ensemble";
(async () => {
  b.resetAll(cx, { layer: "ensemble", team: { build: { agent: { value: "codex" } } },
    options: { stall_after: { from: "ensemble" }, member_limit: { from: "default" }, lang: { from: "ensemble" } } });
  await Promise.all(spawned);
  assert.deepEqual(calls.map((c) => c[2]), ["team.build", "option.stall_after", "option.lang"]);
  const data = { layer: "ensemble", team: {}, default_team: {}, options: { shift_line: { value: 60 } }, choices: {} };
  b.settingsData = { ensemble: data };
  labels = [];
  b.settingsPanel({}, false);
  // 自动换班是能点的开关，默认开，不再写「暂未开放」
  assert.ok(!labels.includes("（默认关） 暂未开放") && labels.includes("指挥自动换班") && labels.includes("这一场 e1") && labels.includes("以后新开的合奏"), labels.join(" | "));
  console.log("ok");
})();
