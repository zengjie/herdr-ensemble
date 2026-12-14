const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const mod = path.join(__dirname, "../herdr-mod/mods/ensemble/main.js");
const source = fs.readFileSync(mod, "utf8").replace(/^import .*;$/gm, "").replace("export default class", "class");

async function testShare(available, { lang = "en", fallback = false, picker = null, timeout = false } = {}) {
  const elements = new Map();
  function element() {
    const data = { handlers: {} };
    const proxy = new Proxy({}, { get: (_, key) => (...args) => {
      if (key === "id") elements.set(args[0], data);
      if (key === "tooltip" || key === "child") data[key] = args[0];
      if (key === "on_click") data.handlers.click = args[0];
      if (key === "on_mouse_down" || key === "on_mouse_up") data.handlers[`${key}:${args[0]}`] = args[1];
      return proxy;
    } });
    return proxy;
  }

  const pending = [], calls = [];
  let hold;
  const cx = {
    spawn: (fn) => pending.push(fn(cx)),
    notify() {},
    timer: { after: (_, fn) => { hold = () => fn(cx); } },
  };
  const reason = fallback ? "Scoring budget exhausted. Using the normal export." : "";
  const exec = async (command, [state, ens, ...args]) => {
    assert.equal(command, "/usr/bin/env");
    assert.equal(state, "ENSEMBLE_STATE_DIR=/tmp/state");
    assert.equal(ens, "/tmp/state/demo/bin/ens");
    calls.push(args);
    if (args.includes("--score-available")) {
      const info = available ? { available, cost: 0.25, currency: "CHF", seconds: 42 } : { available };
      return { code: 0, stdout: JSON.stringify(info), stderr: "" };
    }
    if (timeout && args.includes("--score")) throw new Error("Command timed out");
    return { code: 0, stdout: "/tmp/export.mp4\n", stderr: reason };
  };
  const Board = vm.runInNewContext(`${source}\nEnsembleBoard`, {
    View: class {}, div: element, svg: element, v_flex: element, h_flex: element, exec, checking: () => false,
  });
  const board = Object.assign(new Board(), {
    root: "/tmp/state", dir: "/tmp/state/demo", meta: { lang },
    liveTasks: () => [{ state: "accepted" }], sectionTitle: element, staffView: element, noteMini: element,
  });
  board.useLang();
  const render = () => {
    board.tasksView({ working: "working" }, 500);
    return elements.get("staff-share");
  };

  board.refreshScoreProvider(cx);
  await Promise.all(pending);
  let control = render();
  assert.match(control.tooltip, available ? /chamber-scored|室内乐配乐版/ : /danmaku video/);
  if (available) {
    assert.match(control.tooltip, /0\.25 CHF/);
    assert.match(control.tooltip, /receives the melody|收到旋律/);
  }
  if (picker) {
    if (picker === "lofi") {
      control.handlers["on_mouse_down:right"](null, cx);
    } else {
      control.handlers["on_mouse_down:left"](null, cx);
      hold();
      control.handlers["on_mouse_up:left"](null, cx);
    }
    assert.equal(calls.length, 1);
    render();
    const styles = ["chamber", "lofi", "plain"];
    assert.deepEqual(styles.map((key) => elements.get(`share-${key}`).child),
      ["Chamber score", "Lo-fi score", "Danmaku (no score)"]);
    elements.get(`share-${picker}`).handlers.click(null, cx);
  } else {
    control.handlers["on_mouse_down:left"](null, cx);
    control.handlers["on_mouse_up:left"](null, cx);
    hold();
    assert.equal(board.sharePicker, false);
  }
  assert.ok(board.sharing);
  assert.equal(render().handlers["on_mouse_up:left"], undefined);
  await Promise.all(pending);
  const [, args] = calls;
  assert.equal(calls.length, timeout ? 3 : 2);
  assert.ok(args.includes("--reveal"));
  assert.equal(args.includes("--ask"), picker !== "plain");
  const style = picker ?? (available ? "chamber" : "plain");
  if (style === "plain") {
    assert.ok(!args.includes("--score") && !args.includes("--yes"));
  } else {
    assert.equal(args[args.indexOf("--score") + 1], style);
    assert.ok(args.includes("--yes"));
  }
  assert.equal(board.sharing, false);
  if (fallback) assert.ok(render().tooltip.includes(reason));
  if (timeout) {
    assert.deepEqual(calls[2], args.slice(0, args.indexOf("--ask")));
    assert.match(render().tooltip, /timed out.*Saved the danmaku export/);
  }
}

async function main() {
  await testShare(true, { lang: "zh" });
  await testShare(false);
  await testShare(true, { picker: "lofi" });
  await testShare(true, { picker: "plain" });
  await testShare(true, { fallback: true });
  await testShare(true, { timeout: true });
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
