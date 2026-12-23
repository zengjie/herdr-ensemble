// 指挥一行下面的「换班暂缓：在带 agy swarm」，和换下来的对话里没人协调的 swarm 给用户的那一行（swarmRows）。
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
const now = Date.parse("2026-12-20T05:00:00");
Date.now = () => now;
const b = new Board();
b.resetFor("/x");
const conductor = { terminal: "t1", conductor_program: "antigravity", dismissed: false };
const context = { conductor: { tokens: 460000, window: 512000, limit_hard: 435000, measured_at: "2026-12-20 04:59:00", path: "/c.db" } };
Object.assign(b, { context, members: { conductor }, tasks: [], posts: [], stateOf: () => "working",
  meta: { lang: "zh", cwd: "/m", auto_shift: { state: "waiting", path: "/c.db", swarm_hold: now / 1000, swarm_cap: 486400 } } });
b.useLang();
const all = (el) => texts(el).join("");
const hold = find(b.conductorLine(theme), "swarm-hold");
assert.ok(hold, "在等 swarm 时指挥一行下面有一句");
console.log(`hold: ${all(hold)}`);
// 硬线那一行也不出：场记在处理
assert.equal(b.youItems().find((it) => it.id === "conductor-context"), undefined);
b.meta.auto_shift = { ...b.meta.auto_shift, swarm_hold: undefined };
assert.equal(find(b.conductorLine(theme), "swarm-hold"), null);
const at = now / 1000;
const lost = (title, n, names) => ({ id: title, title, members: n, names, last: at - 3600, folder: `/brain/${title}/swarm` });
b.agySwarm = { swarm: null, orphans: [lost("评审迭代", 3, ["art", "engineer", "monitor"])], at };
let rows = b.swarmRows(theme);
assert.equal(rows.length, 1);
console.log(`orphan: ${all(rows[0])}`);
b.agySwarm.orphans.push(lost("第二个", 2, ["a", "b"]));
rows = b.swarmRows(theme);
assert.equal(rows.length, 1);
console.log(`orphans: ${all(rows[0])}`);
// 场记三分钟没写、或合奏结束：不画
b.agySwarm.at = at - 400;
console.log(`none: ${b.swarmRows(theme).length ? "rows" : "-"}`);
