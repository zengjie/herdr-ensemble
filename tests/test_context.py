"""ens status 的「上下文」一列、context.json、越线提醒。会话文件都是测试自己造的，放在临时目录里。"""
import json
import os
import stat
import time
import uuid
from pathlib import Path

import pytest

from ensemble import cli, context, delivery, store
from ensemble.hc import Hc


# 造会话文件 ---------------------------------------------------------------


def assistant(msg_id, usage=(2, 100, 50), text="好", sidechain=False, model="claude-test"):
    new, read, created = usage
    return json.dumps({
        "parentUuid": "p", "isSidechain": sidechain,
        "message": {"model": model, "id": msg_id, "type": "message", "role": "assistant",
                    "content": [{"type": "text", "text": text}], "stop_reason": "end_turn",
                    "usage": {"input_tokens": new, "cache_creation_input_tokens": created,
                              "cache_read_input_tokens": read, "output_tokens": 9}},
        "type": "assistant"}, separators=(",", ":"), ensure_ascii=False)


def user_line(text="结果"):
    return json.dumps({"parentUuid": "p", "message": {"role": "user", "content": text}, "type": "user"},
                      separators=(",", ":"), ensure_ascii=False)


def blob(text="调试记录"):
    """claude 新版本会写 api-request-blob，里面也带 "role":"assistant"，但不是一次调用。"""
    return json.dumps({"type": "api-request-blob", "sessionId": "s", "hash": "h",
                       "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}},
                      separators=(",", ":"))


def boundary(post=21000):
    return json.dumps({"parentUuid": None, "isSidechain": False, "type": "system", "subtype": "compact_boundary",
                       "content": "Conversation compacted",
                       "compactMetadata": {"trigger": "auto", "preTokens": 700000, "postTokens": post}},
                      separators=(",", ":"))


def codex_count(last_input, total=999999, info=True):
    payload = {"type": "token_count", "info": {"total_token_usage": {"input_tokens": total},
                                               "last_token_usage": {"input_tokens": last_input, "output_tokens": 7},
                                               "model_context_window": 475000} if info else None}
    return json.dumps({"timestamp": "t", "ordinal": 1, "type": "event_msg", "payload": payload}, separators=(",", ":"))


def codex_compacted():
    return json.dumps({"timestamp": "t", "ordinal": 2, "type": "compacted", "payload": {"message": ""}},
                      separators=(",", ":"))


def write(path, lines, final_newline=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + ("\n" if final_newline else ""), encoding="utf-8")
    return path


@pytest.fixture
def home(w, monkeypatch):
    h = w.tmp / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    return h


def claude_session(home, sid, lines):
    return write(home / ".claude" / "projects" / "some-project" / f"{sid}.jsonl", lines)


def status_rows(w):
    rows = {}
    for line in w.ok("status").splitlines()[4:]:
        rows[line.split()[0]] = line
    return rows


# 读文件 -------------------------------------------------------------------


def test_claude_counts_calls_once_and_ignores_debug_records(tmp_path):
    path = write(tmp_path / "s.jsonl", [
        blob(), assistant("m1", (2, 1000, 500)), user_line(), assistant("m1", (2, 1000, 500)),  # 同一次调用写成两行，中间夹着工具结果
        user_line(), assistant("m2", (3, 4000, 600)), blob(), assistant("side", (1, 1, 1), sidechain=True),
        assistant("syn", (0, 0, 0), model="<synthetic>"),
    ])
    r = context.scan("claude", path, None)
    assert (r["tokens"], r["calls"], r["compactions"]) == (3 + 4000 + 600, 2, 0)


def test_claude_compaction_uses_post_tokens_until_next_reply(tmp_path):
    path = write(tmp_path / "s.jsonl", [assistant("m1", (1, 700000, 0)), boundary(21000)])
    r = context.scan("claude", path, None)
    assert (r["tokens"], r["calls"], r["compactions"]) == (21000, 1, 1)
    with open(path, "a") as f:
        f.write(assistant("m2", (1, 22000, 500)) + "\n")
    r = context.scan("claude", path, r | {"path": str(path)})
    assert (r["tokens"], r["calls"], r["compactions"]) == (22501, 2, 1)


def test_incremental_scan_reads_only_new_bytes_and_waits_for_a_half_written_line(tmp_path):
    path = write(tmp_path / "s.jsonl", [assistant("m1", (1, 100, 0))])
    first = context.scan("claude", path, None) | {"path": str(path)}
    line = assistant("m2", (1, 300, 0))
    with open(path, "a") as f:
        f.write(line[:40])  # 还没写完的一行
    half = context.scan("claude", path, first) | {"path": str(path)}
    assert half["calls"] == 1 and half["offset"] == first["offset"]
    with open(path, "a") as f:
        f.write(line[40:] + "\n")
    done = context.scan("claude", path, half)
    assert (done["tokens"], done["calls"]) == (301, 2)
    # 文件被换成更短的新文件：从头算
    write(path, [assistant("n1", (1, 5, 0))])
    again = context.scan("claude", path, done | {"path": str(path)})
    assert (again["tokens"], again["calls"]) == (6, 1)


def test_codex_reads_last_token_count(tmp_path):
    path = write(tmp_path / "rollout.jsonl", [
        codex_count(0, info=False), codex_count(50000, total=50000), codex_count(80000, total=130000),
        codex_compacted(), codex_count(0)])
    r = context.scan("codex", path, None)
    assert (r["tokens"], r["calls"], r["compactions"]) == (0, 3, 1)
    with open(path, "a") as f:
        f.write(codex_count(12000) + "\n")
    assert context.scan("codex", path, r | {"path": str(path)})["tokens"] == 12000


def test_cell_formatting_and_marks():
    assert [context.kilo(n) for n in (999, 1000, 326979, 1_250_000)] == ["999", "1k", "327k", "1.2M"]
    assert context.cell(None) == "-" and context.cell({"tokens": None}) == "-"
    assert context.cell({"tokens": 102343, "calls": 277, "compactions": 1}) == "102k 277次 压缩1次"
    assert context.cell({"tokens": 250000, "calls": 3, "compactions": 0, "limit": 200000}).endswith(" !")
    assert context.cell({"tokens": 250000, "calls": 3, "compactions": 0, "limit": 100000, "limit2": 200000}).endswith(" !!")
    assert context.cell({"tokens": 250000, "calls": 3, "limit": None}) == "250k 3次"  # 读不到窗口：没有线，不标记


def test_codex_window_comes_from_token_count_and_claude_window_from_the_model_catalog(tmp_path, home):
    path = write(tmp_path / "rollout.jsonl", [codex_count(50000)])
    assert context.scan("codex", path, None)["window"] == 475000
    path = write(tmp_path / "s.jsonl", [assistant("m1", (1, 100, 0), model="claude-opus-5-5")])
    got = context.scan("claude", path, None)
    assert got["model"] == "claude-opus-5-5"
    assert context.claude_windows() == {}  # 没有模型目录：读不到，不猜
    catalog(home, {"claude-opus-5-5": 1_000_000, "claude-haiku-4-5-20251001": 200_000})
    assert context.claude_windows() == {"claude-opus-5-5": 1_000_000, "claude-haiku-4-5-20251001": 200_000}


# ens status ---------------------------------------------------------------


def test_status_shows_context_for_claude_and_dash_for_other_programs(w, home):
    w.start()
    w.add("dev")
    w.add("other", agent="echo -i")
    sid = w.members()["dev"]["session_id"]
    claude_session(home, sid, [assistant("m1", (2, 120000, 3000)), assistant("m2", (2, 120000, 3000))])
    rows = status_rows(w)
    assert "上下文" in w.ok("status").splitlines()[5]
    assert rows["dev"].rstrip().endswith("123k 2次")
    assert rows["other"].rstrip().endswith("-") and rows["conductor"].rstrip().endswith("-")


def test_status_without_session_file_is_dash_not_error(w, home):
    w.start()
    w.add("dev")
    assert status_rows(w)["dev"].rstrip().endswith("-")


def test_member_without_recorded_session_id_is_found_through_the_process(w, home):
    """board、design 就是这样量不到：名册里没有 session_id，要从终端里 claude 进程的编号去找。"""
    w.start()
    term = w.add("old")
    sid = str(uuid.uuid4())
    members = json.loads((w.dir / "members.json").read_text())
    del members["members"]["old"]["session_id"]
    (w.dir / "members.json").write_text(json.dumps(members))
    w.hc_edit(lambda st: st["terminals"][term].update(foreground={"pid": 4242, "argv": ["claude"]}))
    claude_session(home, sid, [assistant("m1", (1, 50000, 0))])
    assert status_rows(w)["old"].rstrip().endswith("-")
    write(home / ".claude" / "sessions" / "4242.json", [json.dumps({"pid": 4242, "sessionId": sid})])
    assert status_rows(w)["old"].rstrip().endswith("50k 1次")


def test_conductor_context_is_measured_from_its_terminal_and_shown_with_a_percentage(w, home, monkeypatch):
    """指挥不是 ens 启动的，名册里没写程序：从终端里跑的程序认出来，读法和成员一样。"""
    w.start()
    w.add("dev")
    cterm = w.members()["conductor"]["terminal"]
    sid = str(uuid.uuid4())
    catalog(home, {"claude-test": 1_000_000})
    w.hc_edit(lambda st: st["terminals"][cterm].update(foreground={"pid": 777, "argv": ["claude"]}))
    claude_session(home, sid, [assistant("m1", (1, 250000, 0))])
    assert status_rows(w)["conductor"].rstrip().endswith("-")  # 找不到会话编号：不写，不猜
    write(home / ".claude" / "sessions" / "777.json", [json.dumps({"pid": 777, "sessionId": sid})])
    assert status_rows(w)["conductor"].rstrip().endswith("250k 25% 1次")
    # 看板读 context.json：投递进程把指挥写在顶层 conductor 下，members 里没有它，所以也不会被提醒
    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    d.check_context(0)
    data = json.loads((w.dir / "context.json").read_text())
    assert "conductor" not in data["members"]
    assert (data["conductor"]["tokens"], data["conductor"]["window"], data["conductor"]["limit"]) == (250001, 1_000_000, 400_000)
    assert not scribe(w)


def test_codex_session_found_by_recorded_id_resume_argument_or_open_file(w, home, monkeypatch):
    w.start()
    term = w.add("cx", agent="codex")
    sid = str(uuid.uuid4())
    path = write(home / ".codex" / "sessions" / "2026" / "12" / "13" / f"rollout-2026-12-13T10-00-00-{sid}.jsonl",
                 [codex_count(30000), codex_count(40000)])
    m = w.members()["cx"]
    assert context.session_file(m, {}) is None  # 什么线索都没有，也不去扫目录
    assert context.session_file(dict(m, session_id=sid), {}) == path
    info = {"foreground": {"pid": 1, "argv": ["codex", "resume", sid]}}
    assert context.session_file(m, info) == path
    assert context.session_file(m, {"foreground": {"pid": 1, "argv": ["codex", "resume", "../../x"]}}) is None
    # 最后一招：看进程打开了哪些 rollout 文件，只认主线程那份，子线程（guardian）不算
    child = write(path.with_name(f"rollout-2026-12-13T10-00-01-{uuid.uuid4()}.jsonl"),
                  [json.dumps({"type": "session_meta", "payload": {"parent_thread_id": sid, "source": {"subagent": 1}}})])
    main = write(path.with_name(f"rollout-2026-12-13T10-00-02-{uuid.uuid4()}.jsonl"),
                 [json.dumps({"type": "session_meta", "payload": {"id": "x", "source": "cli"}})])
    monkeypatch.setattr(context, "_open_rollouts", lambda pid: [str(child), str(main)])
    fg = {"foreground": {"pid": 77, "argv": ["codex"]}}
    assert context.session_file(m, fg) is None and context.session_file(m, fg, deep=True) == main
    monkeypatch.setattr(context, "_open_rollouts", lambda pid: [str(child)])
    assert context.session_file(m, fg, deep=True) is None
    members = json.loads((w.dir / "members.json").read_text())
    members["members"]["cx"]["session_id"] = sid
    (w.dir / "members.json").write_text(json.dumps(members))
    assert status_rows(w)["cx"].rstrip().endswith("40k 8% 2次")


def test_status_stays_fast_with_five_members_and_a_50mb_session(w, home, monkeypatch):
    w.start()
    for name in ("a", "b", "c", "d", "e"):
        w.add(name)
    sessions = {n: m["session_id"] for n, m in w.members().items() if m.get("session_id")}
    big = w.tmp / "big.jsonl"
    with open(big, "w", encoding="utf-8") as f:
        for i in range(2500):  # 2500 行、每行约 20 KB
            f.write(assistant(f"m{i}", (1, 5000 + i, 0), text="x" * 20000) + "\n")
            if i % 3 == 0:
                f.write(user_line("y" * 2000) + "\n")
    assert big.stat().st_size > 50_000_000
    target = home / ".claude" / "projects" / "p" / f"{sessions['a']}.jsonl"
    target.parent.mkdir(parents=True)
    os.link(big, target)
    for n in ("b", "c", "d", "e"):
        claude_session(home, sessions[n], [assistant("m1", (1, 1000, 0))])
    # 假 hc 本身是个 python 脚本，起一次就要几十毫秒；这里换成直接输出现成 JSON 的脚本，只量 ens 自己的耗时
    fast = w.tmp / "fasthc"
    fast.write_text(f'#!/bin/sh\ncat "{w.tmp}/terms/$3.json"\n')
    fast.chmod(fast.stat().st_mode | stat.S_IEXEC)
    (w.tmp / "terms").mkdir()
    for addr, rec in w.hc()["terminals"].items():
        (w.tmp / "terms" / f"{addr}.json").write_text(json.dumps(rec))
    monkeypatch.setenv("ENSEMBLE_HC", str(fast))

    # 记录 context.scan 对这份会话文件实际读了多少字节，不依赖机器负载或调度延迟。
    reads = []
    original_lines = context._lines

    def counted_lines(f, start, end, state):
        reads.append((os.fstat(f.fileno()).st_ino, end - start))
        yield from original_lines(f, start, end, state)

    monkeypatch.setattr(context, "_lines", counted_lines)

    def run():
        start = time.perf_counter()
        out = w.ok("status")
        return time.perf_counter() - start, out

    # 小文件和大文件都从已有 offset 增量读同一条追加消息。
    small = w.tmp / "small.jsonl"
    small.write_text(assistant("small", (1, 5000, 0)) + "\n", encoding="utf-8")
    small_state = context.scan("claude", small, None) | {"path": str(small)}
    with open(small, "a", encoding="utf-8") as f:
        f.write(assistant("small-tail", (1, 5001, 0)) + "\n")
    reads.clear()
    context.scan("claude", small, small_state)
    small_read = reads.pop()[1]

    big_state = context.scan("claude", target, None) | {"path": str(target)}
    assert big_state["tokens"] == 7500 and big_state["calls"] == 2500
    with open(target, "a") as f:
        f.write(assistant("tail", (1, 9999, 0)) + "\n")
    reads.clear()
    big_after = context.scan("claude", target, big_state)
    target_reads = [size for inode, size in reads if inode == os.stat(target).st_ino]
    assert target_reads and max(target_reads) <= small_read * 4 + 1024, target_reads
    assert big_after["tokens"] == 10000 and big_after["calls"] == 2501


# context.json 和提醒 ---------------------------------------------------------


def catalog(home, sizes):
    """Claude Code 缓存的模型目录；同目录的 badges 文件不是目录，要被忽略。"""
    models = [{"id": name, "runtime": {"max_input_tokens": size}} for name, size in sizes.items()]
    folder = home / ".claude" / "cache" / "model-catalog"
    write(folder / "abc-5e05-cc.json", [json.dumps({"version": 2, "catalog": {"config": {"models": models}}})])
    write(folder / "abc-5e05-cc.badges.json", [json.dumps({"catalog": {"config": {"models": [
        {"id": "claude-test", "runtime": {"max_input_tokens": 5}}]}}})])


def setup_delivery(w, home, monkeypatch, limit=None, window=1_000_000):
    """一位 claude 成员 dev，会话里 5 万 token。limit 是 ENSEMBLE_CONTEXT_LIMIT；window 是模型目录里 claude-test 的窗口，None 就是目录里没有它。"""
    if limit is None:
        monkeypatch.delenv("ENSEMBLE_CONTEXT_LIMIT", raising=False)
    else:
        monkeypatch.setenv("ENSEMBLE_CONTEXT_LIMIT", limit)
    monkeypatch.setenv("ENSEMBLE_STALL_AFTER", "10")
    if window:
        catalog(home, {"claude-test": window})
    w.start()
    term = w.add("dev")
    # dev 之前已经做完过一项任务：它是长期在场的成员，交了任务也会收到提醒（只有一项任务的见 test_context_quiet.py）
    e = store.Ensemble(w.dir)
    tasks = e.tasks()
    tasks["tasks"].insert(0, {"id": "E-0", "title": "earlier", "owner": "dev", "state": "accepted",
                              "brief_seq": None, "result_seq": None, "blocked_by": []})
    e.save_tasks(tasks)
    sid = w.members()["dev"]["session_id"]
    path = claude_session(home, sid, [assistant("m1", (1, 50000, 0))])
    return delivery.Delivery(store.Ensemble(w.dir), Hc()), path, term


def grow(path, n, tokens):
    with open(path, "a") as f:
        for i in range(n):
            f.write(assistant(f"g{tokens}-{i}", (1, tokens, 0)) + "\n")


def scribe(w):
    return [p for p in w.board() if p["agent"] == "场记" and p.get("kind") != "limits"]


def report_done(w, d, term, tag="done", now=None):
    """成员发 [done]（或 [checkpoint]）；投递进程读到这条帖子，在场记周期没到时也量一次。"""
    w.ok("read", term=term)
    w.ok("post", f"@conductor [{tag}] 好了", term=term)
    d.deliver_once()
    d.check_context(1 if now is None else now)


def test_delivery_writes_context_json_with_window_and_the_members_own_lines(w, home, monkeypatch):
    d, path, term = setup_delivery(w, home, monkeypatch)
    w.add("other", agent="echo -i")
    d.check_context(0)
    data = json.loads((w.dir / "context.json").read_text())
    dev = data["members"]["dev"]
    assert (dev["tokens"], dev["calls"], dev["compactions"]) == (50001, 1, 0) and dev["measured_at"]
    # 1M 窗口的 claude：基础值 400000 和 800000；顶层 limit 是各成员第一道线里最小的，给读不到成员自己 limit 的旧读者
    assert (dev["window"], dev["limit"], dev["limit2"], dev["limit_source"]) == (1_000_000, 400_000, 800_000, "base")
    assert data["limit"] == 400_000 and "conductor" not in data["members"]
    other = data["members"]["other"]
    assert other["tokens"] is None and other["window"] is None and other["limit"] is None  # 读不到的程序也留一条
    assert not scribe(w)
    d.check_context(5)  # 没到下一个周期，不重量
    grow(path, 1, 60000)
    d.check_context(5)
    assert json.loads((w.dir / "context.json").read_text())["members"]["dev"]["calls"] == 1
    d.check_context(10)
    assert json.loads((w.dir / "context.json").read_text())["members"]["dev"]["calls"] == 2


def test_codex_member_gets_sixty_and_eighty_five_percent_of_its_own_window(w, home, monkeypatch):
    monkeypatch.delenv("ENSEMBLE_CONTEXT_LIMIT", raising=False)
    w.start()
    w.add("cx", agent="codex")
    sid = str(uuid.uuid4())
    write(home / ".codex" / "sessions" / "2026" / "12" / "13" / f"rollout-2026-12-13T10-00-00-{sid}.jsonl",
          [codex_count(30000)])
    members = json.loads((w.dir / "members.json").read_text())
    members["members"]["cx"]["session_id"] = sid
    (w.dir / "members.json").write_text(json.dumps(members))
    delivery.Delivery(store.Ensemble(w.dir), Hc()).check_context(0)
    cx = json.loads((w.dir / "context.json").read_text())["members"]["cx"]
    assert (cx["window"], cx["limit"], cx["limit2"]) == (475000, 285000, 403750)


def test_first_line_waits_for_done_second_line_is_immediate_each_once_per_crossing(w, home, monkeypatch):
    d, path, term = setup_delivery(w, home, monkeypatch)
    d.check_context(0)
    grow(path, 1, 450000)  # 越过第一道线 400000，成员还在做事
    d.check_context(10)
    assert not scribe(w)
    assert json.loads((w.dir / "context.json").read_text())["members"]["dev"]["limit"] == 400_000
    report_done(w, d, term, "checkpoint")  # 任务边界：场记紧跟着提醒
    [post] = scribe(w)
    assert post["mentions"] == ["conductor"] and post["text"].startswith("@conductor [context] ")
    for words in ("dev", "450001", "占窗口的 45%", "2 次模型调用", "超过了 400000", "ens rotate dev", "让它继续", "基础值",
                  "社区经验", "context-limits.json", "ens stats"):
        assert words in post["text"], words
    assert "200000" not in post["text"]
    report_done(w, d, term, "done")  # 越线期间再发 [done]：不重复
    d.check_context(30)
    assert len(scribe(w)) == 1
    # 第二道线（800000）越过就发，不等 [done]，文字不同
    grow(path, 1, 850000)
    d.check_context(40)
    assert len(scribe(w)) == 2
    second = scribe(w)[1]["text"]
    for words in ("85%", "自动压缩", "丢细节", "现在就让它写交接说明换人", "超过了第二道线 800000", "占窗口的 85%"):
        assert words in second or words == "85%", words
    assert "让它继续" not in second
    d.check_context(50)
    report_done(w, d, term, "done")
    assert len(scribe(w)) == 2  # 每道线每次越线只发一次
    # 换了新的投递进程也不重复：reminded 记在 context.json 里
    d2 = delivery.Delivery(store.Ensemble(w.dir), Hc())
    d2.check_context(0)
    report_done(w, d2, term, "done")
    assert len(scribe(w)) == 2
    # 压缩后回到第一道线以下，再越线才提醒第二轮
    with open(path, "a") as f:
        f.write(boundary(20000) + "\n")
    d.check_context(60)
    assert json.loads((w.dir / "context.json").read_text())["members"]["dev"]["tokens"] == 20000
    grow(path, 1, 420000)
    d.check_context(70)
    assert len(scribe(w)) == 2  # 又越过第一道线，但还没到任务边界
    report_done(w, d, term, "done")
    assert len(scribe(w)) == 3


def test_a_crossing_noticed_only_at_done_is_reminded_at_that_done(w, home, monkeypatch):
    """场记周期很长时，对话是在两次测量之间越线的：[done] 触发的这次测量发现越线，也算在这个边界上。"""
    d, path, term = setup_delivery(w, home, monkeypatch)
    d.check_context(0)
    grow(path, 1, 450000)
    report_done(w, d, term, "done", now=3)  # 周期没到，但 [done] 强制量一次
    assert len(scribe(w)) == 1


def test_second_line_reminder_covers_the_first_one_too(w, home, monkeypatch):
    d, path, term = setup_delivery(w, home, monkeypatch)
    d.check_context(0)
    grow(path, 1, 850000)  # 一步跨过两道线
    d.check_context(10)
    assert len(scribe(w)) == 1 and "自动压缩" in scribe(w)[0]["text"]
    report_done(w, d, term, "done")
    assert len(scribe(w)) == 1  # 第一道线的提醒不再补发


def test_member_whose_window_cannot_be_read_is_never_reminded(w, home, monkeypatch):
    d, path, term = setup_delivery(w, home, monkeypatch, window=None)  # 模型目录里没有 claude-test
    grow(path, 1, 900000)
    d.check_context(0)
    entry = json.loads((w.dir / "context.json").read_text())["members"]["dev"]
    assert entry["tokens"] == 900001 and entry["window"] is None and entry["limit"] is None and entry["limit2"] is None
    report_done(w, d, term)
    assert not scribe(w)
    assert status_rows(w)["dev"].rstrip().endswith("900k 2次")  # 读不到窗口：照常显示长度，不标记
    # 用户明写绝对数时窗口不是必需的（第二道线没有，因为它按窗口算）
    monkeypatch.setenv("ENSEMBLE_CONTEXT_LIMIT", "300000")
    d.check_context(100)
    report_done(w, d, term)
    [post] = scribe(w)
    assert "超过了 300000" in post["text"] and "占窗口" not in post["text"] and "环境变量 ENSEMBLE_CONTEXT_LIMIT" in post["text"]


def test_environment_variable_forms_percent_absolute_and_zero(w, home, monkeypatch):
    d, path, term = setup_delivery(w, home, monkeypatch, limit="40%")
    d.check_context(0)
    assert json.loads((w.dir / "context.json").read_text())["members"]["dev"]["limit"] == 400_000  # 1M 的 40%
    monkeypatch.setenv("ENSEMBLE_CONTEXT_LIMIT", "120000")
    d.check_context(10)
    grow(path, 1, 150000)
    d.check_context(20)
    assert not scribe(w)
    report_done(w, d, term)
    assert len(scribe(w)) == 1
    monkeypatch.setenv("ENSEMBLE_CONTEXT_LIMIT", "0")  # 0：两道线一起关
    grow(path, 1, 900000)
    d.check_context(30)
    report_done(w, d, term)
    assert len(scribe(w)) == 1 and not w.calls("kill") and not w.members()["dev"]["dismissed"]


def test_reminder_is_in_english_in_an_english_ensemble(w, home, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_CONTEXT_LIMIT", "1000")
    w.ok("new", "Test", "--lang", "en")
    term = w.add("dev", agent="claude")
    claude_session(home, w.members()["dev"]["session_id"], [assistant("m1", (1, 5000, 0))])
    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    d.check_context(0)
    report_done(w, d, term, "done")  # dev 只有一项任务：[done] 之后不提醒，[checkpoint] 也不提醒第一道线
    w.ok("accept", "E-1")
    w.ok("assign", "dev", "Another thing")
    d.deliver_once()
    report_done(w, d, term, "checkpoint", now=10)  # 有了第二项任务，[checkpoint] 才提醒
    [post] = [p for p in w.board() if p["agent"] == "Scribe"]
    assert "ens rotate dev" in post["text"] and "environment variable ENSEMBLE_CONTEXT_LIMIT" in post["text"]
    assert "task boundary" in post["text"] and not any("一" <= c <= "鿿" for c in post["text"])
