// Draw the board staff for an ensemble folder with the real staffView and print, from left to
// right, every note glyph it drew and the height of its head. tests/test_play.py compares this with
// the notes ens play plays. Usage: node mod_staff.cjs <ensemble folder>
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const dir = process.argv[2];
const mod = path.join(__dirname, "../herdr-mod/mods/ensemble/main.js");
const source = fs.readFileSync(mod, "utf8").replace(/^import .*;$/gm, "").replace("export default class", "class");

function element() {
  const proxy = new Proxy({}, { get: () => () => proxy });
  return proxy;
}
const Board = vm.runInNewContext(`${source}\nEnsembleBoard`, {
  View: class {}, div: element, svg: element, v_flex: element, h_flex: element, exec: async () => ({ code: 0 }),
  checking: () => false, agents: () => [], terminals: () => [], panes: () => [], spaces: () => [], props: () => ({}),
});
const read = (name) => JSON.parse(fs.readFileSync(path.join(dir, name), "utf8"));
const board = Object.assign(new Board(), {
  root: path.dirname(dir), dir, meta: read("ensemble.json"), members: read("members.json").members,
  tasks: read("tasks.json").tasks, posts: [], tune: read("score.json"),
});
board.useLang();
const drawn = [];
const glyph = board.glyph.bind(board);
board.glyph = (name, cx, cy, hh, color) => {
  if (["head", "eighth", "quarter", "half", "whole"].includes(name)) drawn.push([name, cy]);
  return glyph(name, cx, cy, hh, color);
};
const t = new Proxy({}, { get: () => "#888888" });
board.staffView(t, 4000);
process.stdout.write(JSON.stringify(drawn));
