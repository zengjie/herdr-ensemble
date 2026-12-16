const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { spawnSync } = require("node:child_process");
const { performance } = require("node:perf_hooks");

const dir = process.argv[2];
const file = path.join(dir, "board.jsonl");
const source = fs.readFileSync(path.join(__dirname, "../herdr-mod/mods/ensemble/main.js"), "utf8")
  .replace(/^import .*;$/gm, "").replace("export default class", "class");
const reads = [], answers = [];
const pending = [], clicks = new Map(), labels = [], bodies = new Map();
function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}
let key;
function element() {
  let id;
  const el = new Proxy({}, { get: (_, method) => (...args) => {
    if (method === "id") id = args[0];
    if (method === "on_click") clicks.set(id, args[0]);
    if (method === "on_key_down") key = args[0];
    if (method === "child" && typeof args[0] === "string") labels.push(args[0]);
    return el;
  } });
  return el;
}
const cx = { notify() {}, stop_propagation() {}, spawn(fn) { pending.push(fn(cx)); } };
const flush = () => Promise.all(pending.splice(0));
async function navigation(b) {
  const anchor = b.scroll;
  b.lookupPost(12, cx);
  await flush();
  assert.equal(b.lookup.post.seq, 12);
  const needle = b.lookup.post.text.slice(0, 22);
  b.findPosts(needle, cx);
  await flush();
  assert.ok(b.lookup.hits.some(hit => hit.seq === 12));
  for (const lang of ["en", "zh"]) for (const narrow of [true, false]) {
    b.meta.lang = lang;
    b.useLang();
    b.feedView({}, narrow);
    key({ key: "escape" }, cx);
    assert.equal(b.lookup, null);
    assert.equal(b.scroll, anchor);
    b.findPosts("#12", cx);
    await flush();
  }
  b.closeLookup();
}
async function searchCases(b) {
  await navigation(b);
  assert.match(b.markdownOf("#12 `#12`"), /ens:post\/12\) `#12`/);
  b.findPosts("none.X", cx);
  await flush();
  assert.equal(b.lookup.count, 0);
  b.filter = { kind: "member", value: "alice" };
  b.findPosts("a.b", cx);
  await flush();
  assert.equal(b.lookup.count, 2);
  b.moveHit(1, cx);
  await flush();
  b.feedView({}, true);
  assert.ok(labels.some(l => l.includes("【A.b】")));
  clicks.get("hit-1")({}, cx);
  await flush();
  assert.equal(b.lookup.index, 0);
  b.filter = { kind: "task", value: "E-1" };
  b.findPosts("a.b", cx);
  await flush();
  assert.equal(b.lookup.count, 0);
  b.filter = null;
  b.onlyNeeds = true;
  b.findPosts("#12", cx);
  await flush();
  assert.equal(b.lookup.count, 0);
  b.findPosts("颜色", cx);
  await flush();
  assert.equal(b.lookup.post.seq, 2);
  b.onlyNeeds = false;
  const release = nextRead = deferred();
  b.findPosts("#12", cx);
  const oldSearch = pending.pop();
  const oldLookup = b.lookup;
  b.findPosts("#5", cx);
  await flush();
  assert.equal(b.lookup.post.seq, 5);
  release.resolve();
  await oldSearch;
  assert.equal(oldLookup.post, undefined, "a superseded query must discard its late page");
  assert.equal(b.lookup.post.seq, 5);
  const other = await open();
  other.findPosts("#12", cx);
  other.resetFor(dir + "-other");
  await flush();
  assert.equal(other.lookup, null);
}
async function referenceCases() {
  const b = await open();
  const original = b.history.references;
  const count = reads.length;
  const url = "https://example.test/稿?a=1&b=2";
  b.history.append([
    { seq: 701, task: "E-1", agent: "d", text: "@conductor [checkpoint] " + url + "。 /甲/报告.md， /乙/报告.md。" },
    { seq: 702, task: "E-2", agent: "d", kind: "handoff", text: "`/已删除 目录/报告.md` commit c01dabc" },
    { seq: 703, task: "E-1", agent: "a", text: "[done] " + url + ", " + url + "3. file:///private/key javascript:foo ftp://host/x\n```sh\ncat /tmp/x\n```" },
    { seq: 704, task: "E-1", agent: "d", text: "https://none.test/" },
  ]);
  b.refLimit = 60;
  b.refScroll = {};
  b.referencesView({});
  const refs = b.referenceGroups();
  assert.equal([...refs.keys()][0], "E-1");
  assert.equal(refs.get("E-1").get(url), 703);
  assert.deepEqual([...refs.get("E-1").keys()], [url, url + "3", "/甲/报告.md", "/乙/报告.md", "/old/report.md"]);
  assert.deepEqual([...refs.get("E-2").keys()], ["/已删除 目录/报告.md", "c01dabc"]);
  b.filter = { kind: "member", value: "d" };
  assert.equal(b.referenceGroups().get("E-1").get(url), 701);
  b.filter = { kind: "task", value: "E-2" };
  assert.equal(b.referenceGroups().size, 1);
  assert.equal(reads.length, count);
  assert.equal(answers.length, 0);
  b.filter = null;
  b.history.references = original.filter(p => p.seq <= 700);
  b.referencesView({});
  clicks.get("source-1")({}, cx);
  await flush();
  assert.equal(b.lookup.post.seq, 3);
  b.closeLookup();
  assert.equal(b.refLimit, 60);
}
async function summaryCases() {
  const b = await open(), other = await open();
  const now = time;
  try {
    assert.equal(b.changesSinceMark(), null);
    b.markCaughtUp(b.history, 700);
    time += 300000;
    assert.equal(b.changesSinceMark(), null);
    b.markCaughtUp(b.history, 700);
    const batch = ["done", "accept", "return", "scope", "scope_stale"].map((kind, i) =>
      ({ kind, seq: 701 + i, agent: "alice", task: "E-1", text: "" }));
    for (const board of [b, other]) {
      board.history.append(batch);
      board.posts = board.history.posts;
    }
    time += 299999;
    assert.equal(b.changesSinceMark(), null);
    time++;
    const expected = { first: 701, end: 705, done: 1, accept: 1, return: 1, scope: 1, questions: 1 };
    assert.deepEqual({ ...other.changesSinceMark() }, expected);
    b.history.partial = true;
    assert.equal(b.changesSinceMark(), null);
    b.history.partial = false;
    b.changesView({}, b.changesSinceMark());
    clicks.get("dismiss-changes")({}, cx);
    assert.equal(b.changesSinceMark(), null);
    assert.equal(other.readMark().seq, 700);
    other.markCaughtUp(other.history, 705);
    b.markCaughtUp(b.history, 701);
    assert.equal(b.readMark().seq, 705);
    assert.equal((await open()).readMark().seq, 705);
    // ens withdraws a question when the Left out line it asked about changes: it no longer waits for the user.
    const asked = other.questionState().open.map(x => x.p.q);
    assert.equal(asked.length, 1);
    other.history.append([{ kind: "withdraw", seq: 706, agent: "Scribe", q: asked[0], text: "", mentions: [] }]);
    other.posts = other.history.posts;
    assert.equal(other.questionState().open.length, 0);
    storage.clear();
    storageFailure = true;
    b.markCaughtUp(b.history, 705);
    assert.ok(b.markFailed);
    assert.equal(b.readMark().seq, 705);
  } finally {
    time = now;
    storageFailure = false;
    storage.clear();
  }
}
const storage = new Map();
let storageFailure = false;
let time = Date.parse("2026-12-13T10:10:00Z");
class Clock extends Date {
  constructor(...args) { super(...(args.length ? args : [time])); }
  static now() { return time; }
}
const input = () => ({
  text: "", value() { return this.text; }, set_value(text) { this.text = text; },
  on() {}, focus() {}, blur() {},
});
const scroll = () => ({ content_size: () => ({ height: 0 }), scroll_to_item() {} });
let nextRead, watched, published;
let boardTerms = [];
const props = { ensemble: path.basename(dir), state_dir: path.dirname(dir) };
const Board = vm.runInNewContext(source + "\nEnsembleBoard", {
  Date: Clock, localStorage: {
    getItem: key => storage.get(key),
    setItem(key, value) { if (storageFailure) throw Error("quota"); storage.set(key, value); },
  },
  View: class {}, div: element, v_flex: element, h_flex: element, svg: element,
  Input: { new: element }, InputState: { new: input }, ScrollHandle: { new: scroll },
  Textarea: { new: element }, TextareaState: { new: (o) => Object.assign(input(o), { set_auto_grow() {} }) },
  TextView: { markdown(id, text) { bodies.set(id, text); return element(); } },
  checking: () => false, props: () => props, theme: () => ({}),
  agents: () => [], terminals: () => boardTerms,
  readTextFile: async file => fs.existsSync(file) ? fs.readFileSync(file, "utf8") : null,
  nextCommand: () => new Promise(() => {}),
  watchFolder() {
    const event = deferred();
    watched.resolve(event.resolve);
    return event.promise;
  },
  shared: () => published,
  setShared(key, value) { assert.equal(key, "ensemble.view"); published = value; },
  async exec(cmd, args) {
    if (cmd === "sh" && args.length === 2) return { code: 0, stdout: "zh\n\n" };
    if (args[4] === path.join(dir, "bin/ens")) {
      answers.push(args.slice(5));
      return { code: 0 };
    }
    assert.equal(cmd, "sh");
    if (nextRead) {
      const hold = nextRead;
      nextRead = null;
      await hold.promise;
    }
    reads.push(Number(args.at(-2)));
    const r = spawnSync(cmd, args, { encoding: "utf8" });
    return { code: r.status, stdout: r.stdout, stderr: r.stderr };
  },
});

const load = name => JSON.parse(fs.readFileSync(path.join(dir, name + ".json")));

async function startupAndHiddenBoard() {
  const b = new Board();
  const roster = load("members").members;
  boardTerms = Object.values(roster).map(m => ({ address: m.terminal, state: "live", status: "idle" }));
  const lifecycle = { ...cx, spawn: fn => { fn(lifecycle); }, timer: { every() {} } };
  // The score provider is independent of loading the board.
  b.refreshScoreProvider = () => { b.scoreLookupDir = b.dir; };
  watched = deferred();
  const start = performance.now();
  b.init({}, lifecycle);
  b.tab = "feed"; b.feedAll = true; // 打开时默认是概览、动态默认折叠日常帖子；这里量的是逐条显示的帖子流
  b.render(lifecycle);
  assert.ok(!bodies.has("p-700-body"));
  const change = await watched.promise;
  b.render(lifecycle);
  const first = performance.now() - start;
  assert.match(bodies.get("p-700-body"), /^最新进度 Latest update/);
  assert.ok(bodies.has("p-699-body") && !bodies.has("p-12-body"));

  // The old post must be drawn in the lookup panel, outside the live feed.
  const jump = performance.now();
  b.lookupPost(12, cx);
  await flush();
  b.render(lifecycle);
  const jumped = performance.now() - jump;
  assert.match(bodies.get("p-12-body"), /长文[\s\S]*`a.B`[\s\S]*A.b$/);
  console.error(`Board JS + file reads (ms): first content ${first.toFixed(1)}, old-post jump ${jumped.toFixed(1)}`);

  const view = () => published?.[props.ensemble];
  assert.equal(view().needs, 1);
  const size = fs.statSync(file).size;
  const answer = { seq: 701, kind: "answer", agent: "user", q: "Q-1", text: "绿色", mentions: ["conductor"] };
  watched = deferred();
  try {
    boardTerms.find(t => t.address === roster.alice.terminal).status = "blocked";
    change([file]);
    // The entrance badge must track both sources without any calls to render.
    const nextChange = await watched.promise;
    assert.equal(view().needs, 2);
    watched = deferred();
    fs.appendFileSync(file, JSON.stringify(answer) + "\n");
    nextChange([file]);
    const lastChange = await watched.promise;
    assert.equal(view().needs, 1);
    watched = deferred();
    boardTerms = boardTerms.filter(t => t.address !== roster.alice.terminal);
    lastChange([file]);
    await watched.promise;
    assert.equal(view().needs, 0);
  } finally {
    fs.truncateSync(file, size);
    storage.clear();
  }
}

async function open() {
  const b = new Board();
  b.resetFor(dir);
  Object.assign(b, {
    meta: load("ensemble"), tasks: load("tasks").tasks, members: load("members").members,
    search: { value() { return ""; }, focus() {}, blur() {}, set_value() {} }, lookupScroll: { scroll_to_item() {} },
    scroll: { content_size: () => ({ height: 0 }) }, pendingAnswers: {}, seen: new Set(),
    reload: async () => {}, stateOf: () => "idle", youItems: () => [], trustItems: () => [], sortedMembers: () => [],
    inputs: { zh: { set_value: text => b.value = text } },
  });
  b.useLang();
  assert.ok(b.historyNotice());
  await b.readBoard();
  return b;
}

async function test() {
  await startupAndHiddenBoard();
  const b = await open();
  await searchCases(b);
  await summaryCases();
  await referenceCases();
  assert.equal(b.historyNotice(), null);
  assert.equal(b.totalPosts(), 700);
  assert.equal(b.posts.length, 500);
  assert.equal(b.needsCount(), 1);
  b.onlyNeeds = true;
  assert.equal(b.visiblePosts()[0].seq, 2);
  const report = b.handItems().find(it => it.key === "task:E-1:3");
  assert.ok(report.at);
  report.act();
  assert.equal(b.visiblePosts()[0].seq, 3);
  assert.equal(b.unreadMentions("alice"), 1);
  assert.equal(b.unreadMentions("conductor"), 1);
  const count = reads.length;
  for (let i = 0; i < 5; i++) { b.handItems(); b.questionState(); b.visiblePosts(); }
  assert.equal(reads.length, count);
  b.members.alice.last_read_seq = 2;
  assert.equal(b.unreadMentions("alice"), 0);
  assert.equal(b.unreadMentions("conductor"), 1);

  b.findPosts("#5", cx);
  await flush();
  const size = fs.statSync(file).size;
  const time = load("ensemble").created;
  const answer = { seq: 701, kind: "answer", agent: "user", q: "Q-1", text: "绿色", time, mentions: ["conductor"] };
  const data = Buffer.from(JSON.stringify(answer) + "\n");
  const cut = data.indexOf("绿") + 1;
  fs.appendFileSync(file, data.subarray(0, cut));
  await b.readBoard();
  assert.ok(b.historyNotice());
  assert.equal(b.needsCount(), 1);
  fs.appendFileSync(file, data.subarray(cut));
  await b.readBoard();
  assert.deepEqual(reads.slice(-2), [size, size]);
  assert.equal(b.historyNotice(), null);
  assert.equal(b.lookup.post.seq, 5);
  b.closeLookup();
  assert.equal(b.needsCount(), 0);
  assert.equal(b.unreadMentions("conductor"), 2);
  assert.equal(b.questionState().answered[0].last.text, "绿色");

  fs.appendFileSync(file, JSON.stringify({ ...answer, seq: 702, text: "蓝色" }) + "\n");
  for (let seq = 703; seq <= 1203; seq++) {
    fs.appendFileSync(file, JSON.stringify({ seq, agent: "alice", text: "ok", time, mentions: [] }) + "\n");
  }
  const reopened = await open();
  assert.equal(reopened.needsCount(), 0);
  assert.equal(reopened.unreadMentions("conductor"), 3);
  const edit = reopened.handItems().find(it => it.key === "answer:Q-1:702");
  edit.edit();
  assert.equal(reopened.value, "蓝色");
  const answerCx = { spawn: fn => fn(answerCx), notify() {}, timer: { after() {} } };
  reopened.sendAnswer("Q-1", "蓝色", answerCx);
  assert.equal(answers.length, 0);
  edit.edit();
  reopened.sendAnswer("Q-1", "--help", answerCx);
  assert.equal(answers.length, 1);
  console.log(JSON.stringify(answers[0]));

  fs.renameSync(file, file + ".old");
  await assert.rejects(reopened.readBoard());
  assert.equal(reopened.totalPosts(), 1203);
  const replacement = JSON.stringify({ seq: 1, agent: "alice", text: "a".repeat(600000) }) + "\n";
  fs.writeFileSync(file, replacement);
  await reopened.readBoard();
  assert.equal(reopened.totalPosts(), 1);
  assert.equal(reopened.unreadMentions("conductor"), 0);
  assert.equal(reopened.questionState().answered.length, 0);
  fs.truncateSync(file);
  await reopened.readBoard();
  assert.equal(reopened.historyNotice(), null);
  assert.equal(reopened.totalPosts(), 0);
  fs.renameSync(file + ".old", file);
}
test().catch(err => { console.error(err); process.exitCode = 1; });
