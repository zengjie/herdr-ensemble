// 成员小块上的上下文进度条：读的是真实测量代码写出的 context.json（argv[2]），不是手写字段。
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
const [file, members] = [process.argv[2], JSON.parse(process.argv[3])];
const context = JSON.parse(fs.readFileSync(file, "utf8"));
const now = Date.parse(context.measured_at.replace(" ", "T")) + 60000; // 测量后一分钟看板
Date.now = () => now;
const b = new Board();
b.resetFor("/x");
Object.assign(b, { context, members, tasks: [], meta: { lang: "zh", cwd: "/m" }, stateOf: () => "working" });
b.useLang();
for (const name of Object.keys(members)) {
  const chip = b.memberChip(theme, { name, m: members[name], st: "working" });
  const badge = find(chip, `ctx-${name}`);
  assert.ok(badge, `${name} 的小块上没有进度条`);
  const pct = Math.round(context.members[name].tokens / context.members[name].window * 100);
  assert.deepEqual(texts(badge), [`${pct}%`], name);
  // 没越线：条用强调色，数字用 muted；dim 放在 border 轨道上看不清，不能再用
  const colors = JSON.stringify(badge.__rec, (k, v) => v && v.__rec ? v.__rec : v);
  assert.ok(colors.includes("#ACCENT") && colors.includes("#MUTED") && !colors.includes("#DIM"), `${name} 的颜色: ${colors}`);
  console.log(`${name}: ${pct}%`);
}
// 测量过了 30 分钟，什么都不画
Date.now = () => now + 31 * 60000;
for (const name of Object.keys(members)) assert.equal(find(b.memberChip(theme, { name, m: members[name], st: "working" }), `ctx-${name}`), null);
