// 两次重读同时跑（回答问题后的重读和监听目录的循环）：看板不能把读帖子的位置记错，后来的问题要照常出现。
// 用 node 的 vm 载入 main.js，exec 真的运行 sh，状态目录由 test_board_reload.py 建在临时目录里。
const fs = require("fs"), path = require("path"), vm = require("vm"), { spawn } = require("child_process");
const assert = require("node:assert/strict");
const root = process.argv[2];
const source = fs.readFileSync(path.join(__dirname, "../herdr-mod/mods/ensemble/main.js"), "utf8")
  .replace(/^import .*;$/gm, "").replace("export default class", "class");
const el = () => new Proxy({}, { get: () => () => el() });
const input = () => ({ text: "", value() { return this.text; }, set_value(t) { this.text = t; }, on() {}, set_auto_grow() {} });
const ctx = {
  Date, View: class {}, div: el, svg: el, image: el, v_flex: el, h_flex: el, Input: { new: el }, InputState: { new: input },
  Textarea: { new: el }, TextareaState: { new: input }, TextView: { markdown: el },
  ScrollHandle: { new: () => ({ content_size: () => ({ height: 0 }), scroll_to_item() {} }) },
  checking: () => false, props: () => ({ space: "spcA", state_dir: root }),
  spaces: () => [{ id: "spcA", folder: "/work", active: true, tabs: [] }], panes: () => [], agents: () => [], terminals: () => [],
  run() {}, theme: () => ({}), home: () => "/nohome", shared: () => ({}), setShared() {}, nextCommand: () => new Promise(() => {}),
  readTextFile: async (f) => { if (!fs.existsSync(f)) throw new Error("missing"); return fs.readFileSync(f, "utf8"); },
  // 只真的运行读帖子和列合奏的两段脚本；ens 的调用（写谱、读语言）都当作没有输出
  exec: (cmd, args) => !/^(set -e|for d in)/.test(args[1] ?? "") ? Promise.resolve({ code: 0, stdout: "", stderr: "" }) : new Promise((done) => {
    const p = spawn(cmd, args); let out = "", err = "";
    p.stdout.on("data", (d) => out += d); p.stderr.on("data", (d) => err += d);
    p.on("close", (code) => done({ code, stdout: out, stderr: err }));
  }),
  localStorage: { getItem: () => null, setItem() {} },
};
const Board = vm.runInNewContext(source + "\nEnsembleBoard", ctx);
const board = path.join(root, "0101-0000-abcd", "board.jsonl");
const post = (seq, extra) => JSON.stringify({ seq, time: `2026-01-01 00:0${seq}:00`, mentions: [], ...extra }) + "\n";
(async () => {
  fs.writeFileSync(board, post(1, { agent: "conductor", kind: "question", q: "Q-1", text: "要不要先做跳跃？「先跳」还是「先跑」", options: ["先跳", "先跑"] }));
  const b = new Board();
  const cx = { notify() {}, spawn(fn) { return fn(cx); }, timer: { every() {}, after() {} }, sleep: () => new Promise(() => {}) };
  b.init({}, cx);
  for (let i = 0; i < 50 && !b.history; i++) await new Promise((r) => setTimeout(r, 20));
  assert.equal(b.questionState().open.map((x) => x.p.q).join(","), "Q-1");
  fs.appendFileSync(board, post(2, { agent: "user", kind: "answer", q: "Q-1", text: "先跳" }) +
    post(3, { agent: "Scribe", kind: "scope", text: "用户同意了 Q-1，范围照旧。".repeat(20) }));
  await Promise.all([b.reload(), b.reload(), b.reload()]);
  fs.appendFileSync(board, post(4, { agent: "conductor", kind: "question", q: "Q-2", text: "第二个问题，带很长的选项。".repeat(10), options: ["甲".repeat(120), "乙".repeat(120)] }));
  await b.reload();
  assert.equal(b.error, null);
  assert.equal(b.posts.map((p) => p.seq).join(","), "1,2,3,4");
  assert.equal(b.questionState().open.map((x) => x.p.q).join(","), "Q-2");
  assert.equal(b.needsCount(), 1);
  console.log("ok");
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
