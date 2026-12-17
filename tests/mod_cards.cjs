const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { spawnSync } = require("node:child_process");
const source = fs.readFileSync(path.join(__dirname, "../herdr-mod/mods/ensemble/main.js"), "utf8")
  .replace(/^import .*;$/gm, "").replace("export default class", "class");

const calls = [], clicks = new Map(), labels = [], pending = [], jumps = [];
function element() {
  let id;
  const el = new Proxy({}, { get: (_, method) => (...args) => {
    if (method === "when" && args[0]) args[1](el);
    if (method === "id") id = args[0];
    if (method === "on_click") clicks.set(id, args[0]);
    if (method === "child" && typeof args[0] === "string") labels.push(args[0]);
    return el;
  } });
  return el;
}
const cx = { notify() {}, spawn(fn) { pending.push(fn(cx)); }, timer: { after() {} } };
const now = Date.parse("2026-12-13T10:10:00Z");
Date.now = () => now;
let respond = () => { throw Error("timeout"); };
const Board = vm.runInNewContext(source + "\nEnsembleBoard", {
  Date, View: class {}, checking: () => false, props: () => ({}), div: element, svg: element, v_flex: element, h_flex: element,
  Input: { new: element }, TextView: { markdown: element },
  async exec(cmd, args) { calls.push([cmd, ...args]); return respond(); },
});
function board(lang = "en", agent = "codex") {
  const b = new Board();
  const root = process.argv[2];
  b.resetFor(root + "/demo");
  const q = { p: { seq: 1, q: "Q-1", text: "?", agent: "conductor" }, last: null };
  Object.assign(b, {
    root, meta: { lang, cwd: "/main" }, history: { questions: new Map([["Q-1", q]]), lastBy: new Map([["conductor", 1]]) },
    members: { dev: { agent, terminal: "t1", workspace: "/work", startup_prompt:
      { kind: "trust", terminal: "t1", at: Date.now()/1000 - 120, cwd: "/work2" } } },
    stateOf: () => "none", voiceOf: () => null, agentOf: () => null, peek: t => jumps.push(t),
    reload: async () => {}, markdownOf: text => text, value: "",
    inputs: { [lang]: { set_value: text => b.value = text, value: () => b.value } },
  });
  b.useLang();
  // 「全部合奏」在顶栏，不在「等你处理的事」里：两样都画
  b.draw = narrow => { clicks.clear(); labels.length = 0; b.attentionView({}, narrow); b.allButton({}); };
  return b;
}
async function test() {
  for (const lang of ["en", "zh"]) for (const narrow of [true, false]) {
    for (const agent of ["pi", "codex", "claude", "agy", "grok"]) {
      const b = board(lang, agent);
      b.draw(narrow);
      assert.equal(clicks.has("trust-n-dev"), !["pi", "codex"].includes(agent));
      assert.ok(clicks.has("trust-y-dev"));
      assert.ok(b.trustWhere(b.members.dev, "/work2").other);
      assert.ok(!b.trustWhere(b.members.dev, "/work/src").other);
      b.fromSnapshot = true;
      b.draw(narrow);
      assert.ok(!clicks.has("trust-y-dev"));
      b.fromSnapshot = false;
      for (const kind of ["update", "unknown", "permission", "question", "trust"]) {
        const m = b.members.dev;
        m.startup_prompt = { kind, at: Date.now()/1000 - 120, terminal: "t1", msg: "private" };
        b.stateOf = () => kind === "unknown" ? "blocked" : "none";
        b.draw(narrow);
        assert.equal(b.youItems().length, 1);
        assert.equal(b.needsCount(), 2);
        assert.ok(!labels.join("").includes("private") && !clicks.has("trust-y-dev"));
        assert.ok(labels.some(s => s.includes("2")));
        clicks.get("ab-dev-b")({}, cx);
        assert.equal(jumps.at(-1), "t1");
      }
      const oldButton = clicks.get("ab-dev-b");
      b.members.dev = { ...b.members.dev, terminal: "t2" };
      const before = jumps.length;
      oldButton({}, cx);
      assert.equal(jumps.length, before, "a prompt from the previous terminal cannot open it");
      assert.equal(b.youItems().length, 0);
      delete b.members.dev.startup_prompt;
      assert.equal(b.needsCount(), 1);
    }
  }
  const b = board();
  b.draw(false);
  const press = clicks.get("trust-y-dev");
  press({}, cx);
  press({}, cx);
  assert.equal(calls.length, 1);
  assert.deepEqual(JSON.parse(calls[0].at(-1)).slice(0, 4), ["t1", "codex", "/work", "/work2"]);
  b.members.dev.terminal = "t2";
  await Promise.all(pending);
  press({}, cx);
  assert.equal(calls.length, 1);
  assert.equal(Object.keys(b.trustError).length, 0);
  const a = board();
  let finishAnswer;
  respond = () => new Promise((_, reject) => { finishAnswer = reject; });
  const q = a.history.questions.get("Q-1");
  q.last = { text: "A", seq: 5 };
  a.editAnswer("Q-1", q.last);
  a.value = "draft";
  a.draw(false);
  const send = clicks.get("qs-Q-1");
  q.last = { text: "B", seq: 6 };
  send({}, cx);
  send({}, cx);
  finishAnswer(new Error("timeout"));
  await Promise.all(pending);
  assert.equal(calls.length, 2);
  assert.equal(calls[1][calls[1].indexOf("--previous")+1], "5");
  a.draw(false);
  assert.ok(labels.includes("Current answer: B"));
  assert.equal(a.value, "draft");
  assert.ok(labels.some(s => s.includes("unconfirmed")));
  q.last = { text: "draft", seq: 7 };
  a.questionState();
  assert.equal(a.editing, null);
  const c = board();
  c.draw(false);
  c.sendAnswer("Q-1", "test", cx);
  c.resetFor(c.root + "/other");
  finishAnswer(new Error("timeout"));
  await Promise.all(pending);
  assert.equal(c.editing, null);
  assert.equal(c.value, "");
  assert.equal(Object.keys(c.drafts).length, 0);

  for (const lang of ["en", "zh"]) for (const narrow of [true, false]) {
    const b = board(lang), timers = [], selected = [];
    const context = { notify() {}, spawn(fn) { pending.push(fn(context)); },
      timer: { after(ms, fn) { assert.equal(ms, 30000); timers.push(fn); } } };
    const report = { ensembles: ["t7", "t71"].map((terminal, i) => ({
      id: "group" + i, title: "Same", cwd: "/work/" + i, items: [
        { kind: "permission", member: "dev", terminal, age_seconds: 60 },
        { kind: "ask", q: "Q-2", text: "Which?", member: "conductor", terminal: "t1", age_seconds: 8 },
      ],
    })) };
    let reads = 0;
    b.runEns = async (_, args) => {
      assert.equal(args.join(" "), "survey --pending");
      reads++;
      return { code: 0, stdout: JSON.stringify(report) };
    };
    b.openBoardTab = id => selected.push(id);
    b.draw(narrow);
    assert.equal(reads, 0);
    const open = clicks.get("all-ensembles");
    await open(null, context);
    await Promise.all(pending);
    const render = () => b.overviewView({}, element(), narrow);
    render();
    assert.equal(reads, 1);
    for (const text of ["group0", "group1", "t7", "t71", "/work/1", lang === "en" ? "All ensembles" : "全部合奏"])
      assert.ok(labels.includes(text));
    clicks.get("jump-group1-0")(null, context);
    assert.equal(jumps.at(-1), "t71");
    timers.shift()(context);
    await Promise.all(pending);
    assert.equal(reads, 2);
    render();
    clicks.get("overview-back")(null, context);
    timers.shift()(context);
    assert.equal(reads, 2);
    assert.deepEqual(selected, []);
    open(null, context);
    await Promise.all(pending);
    render();
    clicks.get("jump-group0-1")(null, context);
    assert.deepEqual(selected, ["group0"]);
    assert.equal(b.overview, null);
  }

  // A Left out line the user has not agreed to is labelled as waiting for the user's answer.
  for (const lang of ["en", "zh"]) {
    const s = board(lang);
    const scope = { request: "Make the game", done_when: "Playable", left_out: "Skip art", updated_at: "2026-12-13 10:00:00" };
    s.meta.scope = { ...scope, left_out_state: "proposed", left_out_q: "Q-2" };
    labels.length = 0;
    s.scopeView({});
    assert.ok(labels.includes(lang === "en" ? "Left out · proposed (Q-2)" : "不做的部分 · 待你确认 Q-2"));
    s.meta.scope = { ...scope, left_out_state: "agreed", left_out_q: "Q-2" };
    labels.length = 0;
    s.scopeView({});
    assert.ok(labels.includes(lang === "en" ? "Left out" : "不做的部分"));
  }

  // The goal comes first; a latest request that differs gets its own line. An old scope without a goal shows one line.
  for (const lang of ["en", "zh"]) {
    const s = board(lang);
    const scope = { request: "keep going", done_when: "Playable", left_out: "nothing", updated_at: "2026-12-13 10:00:00" };
    s.meta.scope = { ...scope, goal: "Make the game" };
    labels.length = 0;
    s.scopeView({});
    const goal = lang === "en" ? "User goal" : "用户的目标", latest = lang === "en" ? "Latest request" : "最近的要求";
    assert.ok(labels.indexOf(goal) >= 0 && labels.indexOf(goal) < labels.indexOf(latest));
    s.meta.scope = { ...scope, request: "Make the game", goal: "Make the game" };
    labels.length = 0;
    s.scopeView({});
    assert.ok(!labels.includes(latest) && !labels.includes(goal));
    delete s.meta.scope.goal;
    labels.length = 0;
    s.scopeView({});
    assert.ok(!labels.includes(latest) && labels.includes(lang === "en" ? "User request" : "用户原话"));
  }

  // Execute the actual shell dispatcher with a missing shim and a shim that fails after writing.
  const [cmd, ...args] = calls[1];
  const root = process.argv[2], log = path.join(root, "calls"), shim = args[4];
  fs.mkdirSync(path.dirname(shim), { recursive: true });
  fs.writeFileSync(path.join(root, "ens"), '#!/bin/sh\necho path >> "$ENSEMBLE_STATE_DIR/calls"\n', { mode: 0o755 });
  const run = () => spawnSync(cmd, args, { env: { PATH: root + ":/bin" } }).status;
  assert.equal(run(), 0);
  fs.writeFileSync(shim, '#!/bin/sh\necho shim >> "$ENSEMBLE_STATE_DIR/calls"\nexit 1\n', { mode: 0o755 });
  assert.equal(run(), 1);
  assert.equal(fs.readFileSync(log, "utf8"), "path\nshim\n");

  // Attachments: one row per file under the post, a click opens it; files outside notes/ of the state root are not drawn.
  for (const lang of ["en", "zh"]) {
    const a = board(lang);
    const stored = `${root}/1217-0000-abcd/notes/E-1-dev-5.log`;
    const p = { seq: 5, agent: "dev", text: `@conductor [done] ok\n\nAttachment: ${stored} (1.5 KB)`,
      attachments: [{ path: stored, name: "pytest.log", size: 1536 }, { path: "/etc/passwd", name: "passwd", size: 10 }] };
    labels.length = 0;
    clicks.clear();
    const rows = a.attachmentRows({}, p);
    assert.equal(rows.length, 1);
    assert.ok(labels.includes(lang === "en" ? "Attachment pytest.log · 1.5 KB" : "附件 pytest.log · 1.5 KB"));
    const opens = calls.length;
    clicks.get("pf-5-0")({}, cx);
    assert.deepEqual(calls.slice(opens), [["open", stored]]);
  }
  const strip = vm.runInNewContext(source + "\nstripAttachments", {
    Date, View: class {}, checking: () => false, div: element, svg: element, v_flex: element, h_flex: element,
    Input: { new: element }, TextView: { markdown: element }, exec: async () => {},
  });
  assert.equal(strip("done\n\n附件：/s/notes/a.md（1 B）", [{ path: "/s/notes/a.md" }]), "done");
  assert.equal(strip("done", undefined), "done");
}
test().catch(err => { console.error(err); process.exitCode = 1; });
