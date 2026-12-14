"""交付记录和 ens stats：每次验收、打回追加一行；按程序、模型和对话长度分档；只给建议，不自己改线。"""
import json

import pytest

from test_context import assistant, catalog, claude_session, home, write  # noqa: F401


@pytest.fixture(autouse=True)
def no_env(monkeypatch):
    monkeypatch.delenv("ENSEMBLE_CONTEXT_LIMIT", raising=False)


def stats_lines(w):
    p = w.root / "context-stats.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


def deliver(w, home, term, tokens, name="dev"):
    """成员的会话长到 tokens，然后发 [done]。"""
    sid = w.members()[name]["session_id"]
    path = next((home / ".claude" / "projects").glob(f"*/{sid}.jsonl"), None) or claude_session(home, sid, [])
    with open(path, "a") as f:
        f.write(assistant(f"m{tokens}-{len(path.read_text())}", (1, tokens, 0)) + "\n")
    w.ok("read", term=term)
    code, out, err = w.ens("post", "@conductor [done] 好了", term=term)
    assert code == 0, err


def test_accept_and_return_append_one_line_without_any_text(w, home, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_STATE_DIR", str(w.root))
    catalog(home, {"claude-test": 1_000_000})
    w.start()
    term = w.add("dev", model="opus", effort="high", brief="机密的任务标题 SECRET")
    deliver(w, home, term, 312_000)
    task = next(iter(w.tasks().values()))
    assert task["delivered"] == {"agent": "claude", "model": "opus", "effort": "high", "tokens": 312_001, "window": 1_000_000}
    w.ok("return", task["id"], "不对，SECRET 重做", term="t1")
    deliver(w, home, term, 330_000)
    w.ok("accept", task["id"], term="t1")
    rows = stats_lines(w)
    assert [r["result"] for r in rows] == ["returned", "accepted"]
    assert rows[0] | {"time": 0} == {"time": 0, "agent": "claude", "model": "opus", "effort": "high", "tokens": 312_001,
                                    "window": 1_000_000, "ratio": 0.312, "result": "returned"}
    assert rows[1]["tokens"] == 330_001  # 每次交付各记各的长度
    assert "SECRET" not in (w.root / "context-stats.jsonl").read_text()


def test_nothing_is_recorded_when_the_conversation_length_is_unknown(w, home):
    w.start()
    term = w.add("dev", agent="echo -i")  # 读不到会话文件的程序
    w.ok("read", term=term)
    w.ok("post", "@conductor [done] 好了", term=term)
    w.ok("accept", "E-1", term="t1")
    assert stats_lines(w) == []


def test_without_data_ens_stats_says_so_in_one_sentence(w):
    out = w.ok("stats", term=None)
    assert out.count("\n") == 1 and "还没有交付记录" in out and "context-stats.jsonl" in out
    assert "No delivery records" in w.ens("stats", term=None, env={"ENSEMBLE_LANG": "en"})[1]


def write_rows(w, rows):
    w.root.mkdir(parents=True, exist_ok=True)
    (w.root / "context-stats.jsonl").write_text("".join(json.dumps(
        {"time": "t", "agent": a, "model": m, "effort": "high", "tokens": t, "window": 1_000_000, "ratio": t / 1e6, "result": r}) + "\n"
        for a, m, t, r in rows) + "not json\n")


def test_stats_groups_by_program_and_model_and_bucket_and_marks_small_samples(w):
    rows = [("claude", "opus", 50_000 + i, "accepted") for i in range(8)] + [("claude", "opus", 60_000, "returned")]
    rows += [("claude", "opus", 350_000, "accepted")] * 2 + [("claude", "opus", 360_000, "returned")]
    rows += [("codex", "gpt", 120_000, "accepted")]
    write_rows(w, rows)
    out = w.ok("stats", term=None)
    assert "共 13 条交付记录" in out and "不能当成" in out and "不含任务标题" in out
    assert "claude opus" in out and "codex gpt" in out
    first = [l for l in out.splitlines() if l.strip().startswith("0–100k")]
    assert first[0].split()[1:] == ["9", "1", "11%"]
    assert any(l.strip().startswith("300k–400k") and "样本太少" in l and l.split()[1] == "3" for l in out.splitlines())
    assert "建议" not in out
    wide = w.ok("stats", "--bin", "500000", term=None)
    assert "0–500k" in wide and "300k–400k" not in wide


def test_a_clearly_higher_return_rate_with_enough_samples_gives_a_suggestion_and_never_changes_anything(w):
    # 短的各档：12 次交付、1 次打回（8%）；300k 一档：6 次交付、4 次打回（67%）
    rows = [("claude", "opus", 50_000, "accepted")] * 11 + [("claude", "opus", 50_000, "returned")]
    rows += [("claude", "opus", 320_000, "accepted")] * 2 + [("claude", "opus", 330_000, "returned")] * 4
    write_rows(w, rows)
    before = sorted(p.name for p in w.root.iterdir())
    out = w.ok("stats", term=None)
    assert "建议（ens 不会自己改线）" in out and "300k 以上一档的打回率是 67%（6 次）" in out and "8%（12 次）" in out
    assert "ens ask" in out and '"claude:opus": 300000' in out and "第一道线设到 300k" in out
    assert {p.name for p in w.root.iterdir()} == {*before, "usage.jsonl", "usage.lock"}
    assert not (w.root / "context-limits.json").exists()


def test_no_suggestion_when_samples_are_few_gap_is_small_or_the_line_is_already_earlier(w):
    # 样本不够：那一档只有 4 次
    rows = [("claude", "opus", 50_000, "accepted")] * 12 + [("claude", "opus", 320_000, "returned")] * 4
    write_rows(w, rows)
    assert "建议" not in w.ok("stats", term=None)
    # 差距不够：短的 25%，长的 40%
    rows = [("claude", "opus", 50_000, "accepted")] * 9 + [("claude", "opus", 50_000, "returned")] * 3
    rows += [("claude", "opus", 320_000, "accepted")] * 3 + [("claude", "opus", 320_000, "returned")] * 2
    write_rows(w, rows)
    assert "建议" not in w.ok("stats", term=None)
    # 现在的线已经比这一档早：1M 窗口下用户把线设在 200000
    rows = [("claude", "opus", 50_000, "accepted")] * 12 + [("claude", "opus", 320_000, "returned")] * 6
    write_rows(w, rows)
    assert "建议" in w.ok("stats", term=None)
    (w.root / "context-limits.json").write_text(json.dumps({"claude": 200_000}))
    assert "建议" not in w.ok("stats", term=None)

