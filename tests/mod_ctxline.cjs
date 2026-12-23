// 「等你处理的事」里指挥该换班的一行：读真实测量代码写出的 context.json（argv[2]），名册 argv[3]，argv[4] 是 below 或 over。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../herdr-mod/mods/ensemble/main.js"), "utf8")
  .replace(/^import .*;$/gm, "").replace("export default class", "class");

// 每个元素记下自己的 id、文字、背景色、文字色，和子元素；之后按 id 找
function element() {
  const rec = { kids: [], bg: null, text: null, id: null };
  const el = new Proxy({}, { get: (_, method) => {
    if (method === "__rec") return rec;
    return (...args) => {
      if (method === "id") rec.id = args[0];
      if (method === "bg") rec.bg = args[0];
      if (method === "text_color") rec.text = args[0];
      if (method === "when" && args[0]) args[1](el);
      if (method === "child") rec.kids.push(args[0]);
      if (method === "children") rec.kids.push(...args[0]);
      return el;
    };
  } });
  return el;
}
const Board = vm.runInNewContext(source + "\nEnsembleBoard", {
  Date, View: class {}, checking: () => false, props: () => ({}), div: element, svg: element, v_flex: element, h_flex: element,
  Input: { new: element }, TextView: { markdown: element }, async exec() { throw Error("no"); },
});
const theme = { accent: "#ACCENT", muted: "#MUTED", dim: "#DIM", border: "#BORDER", blocked: "#RED", ansi3: "#AMBER",
  foreground: "#FG", surface: "#S", selected: "#SEL", hover: "#H", raised: "#R", background: "#BG", working: "#W", done: "#D" };
function find(el, id) {
  const rec = el.__rec;
  if (rec.id === id) return el;
  for (const k of rec.kids) if (k && typeof k === "object") { const f = find(k, id); if (f) return f; }
  return null;
}
function texts(el, out = []) {
  const rec = el.__rec;
  for (const k of rec.kids) typeof k === "string" ? out.push(k) : k && typeof k === "object" && texts(k, out);
  return out;
}
const [file, members, mode] = [process.argv[2], JSON.parse(process.argv[3]), process.argv[4]];
const extraMeta = process.argv[5] ? JSON.parse(process.argv[5]) : {};  // 例如 ensemble.json 的 auto_shift
const context = JSON.parse(fs.readFileSync(file, "utf8"));
const now = Date.parse(context.measured_at.replace(" ", "T")) + 60000;
Date.now = () => now;
const b = new Board();
b.resetFor("/x");
Object.assign(b, { context, members, tasks: [], posts: [], meta: { lang: "zh", cwd: "/m", ...extraMeta }, stateOf: () => "working" });
b.useLang();
const line = () => b.youItems().find((it) => it.id === "conductor-context");
if (mode === "below") {
  assert.equal(line(), undefined);
  console.log("no line");
  process.exit(0);
}
const it = line();
assert.ok(it, "硬线以上应有一行");
assert.equal(it.button, "换班 ▾");
it.act(); // 就地展开换班面板
assert.equal(b.shiftMenu, true);
assert.equal(b.shiftAt, "attention");
assert.deepEqual(texts(find(b.shiftMenuView(theme), "shift-note-state")), ["还没登记交接说明。换班不等它：新一班从 ens 按看板整理的摘要接着做"]);
b.meta.handoff_note = { path: "/n.md", time: now / 1000 - 3600, seq: 3 };
b.posts = [{ seq: 9 }];
assert.match(texts(find(b.shiftMenuView(theme), "shift-note-state"))[0], /^交接说明 \d\d:\d\d 登记，之后看板上又有 6 条帖子/);
console.log(`line: ${it.text}`);
// 指挥离场、测量过了 30 分钟：都不画
b.members = { ...members, conductor: { ...members.conductor, dismissed: true } };
assert.equal(line(), undefined);
b.members = members;
Date.now = () => now + 31 * 60000;
assert.equal(line(), undefined);
