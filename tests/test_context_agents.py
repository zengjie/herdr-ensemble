"""agy、pi、grok 的对话长度。会话文件的格式照 2026-12-13 在真实终端里看到的原样造，放在临时目录里。"""
import json
import sqlite3
import uuid
from pathlib import Path

import pytest

from ensemble import agents, context


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def home(w, monkeypatch):
    h = w.tmp / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("PI_CODING_AGENT_DIR", raising=False)
    return h


def status_rows(w):
    return {line.split()[0]: line for line in w.ok("status").splitlines()[4:]}


def set_session(w, name, sid):
    members = json.loads((w.dir / "members.json").read_text())
    members["members"][name]["session_id"] = sid
    (w.dir / "members.json").write_text(json.dumps(members))


# agy ----------------------------------------------------------------------


def varint(n):
    out = b""
    while True:
        byte = n & 127
        n >>= 7
        out += bytes([byte | (128 if n else 0)])
        if not n:
            return out


def field(number, value):
    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    return varint(number << 3 | 2) + varint(len(value)) + value


def agy_row(used, window=512000):
    """gen_metadata 里一行：字段 1 里的字段 9 里的字段 10，它的字段 1 是已用，字段 4 是窗口。"""
    usage = field(1, used) + field(4, window)
    return field(2, b"\x01") + field(4, b"abc") + field(1, field(3, 1533) + field(9, field(2, 2 ** 64 - 1) + field(10, usage)))


def agy_db(home, sid, rows):
    path = home / ".gemini" / "antigravity-cli" / "conversations" / f"{sid}.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE gen_metadata (idx integer, data blob, size integer NOT NULL DEFAULT 0, PRIMARY KEY (idx))")
    db.executemany("INSERT INTO gen_metadata (idx, data) VALUES (?, ?)", list(enumerate(rows)))
    db.commit()
    db.close()
    return path


def test_agy_reads_the_newest_row_and_its_window(home):
    path = agy_db(home, str(uuid.uuid4()), [agy_row(30879), agy_row(31220), agy_row(32799)])
    got = context.scan("agy", path, None)
    assert got["tokens"] == 32799 and got["window"] == 512000 and got["calls"] == 3


def test_agy_skips_rows_without_usage_and_keeps_the_previous_number_when_none_has_it(home):
    path = agy_db(home, str(uuid.uuid4()), [agy_row(30000), field(2, b"\x01")])
    assert context.scan("agy", path, None)["tokens"] == 30000
    empty = agy_db(home, str(uuid.uuid4()), [field(2, b"\x01")])
    assert context.scan("agy", empty, {"path": str(empty), "tokens": 111, "window": 512000})["tokens"] == 111
    assert context.scan("agy", empty, None)["tokens"] is None


def test_agy_unreadable_file_is_reported_as_missing_not_as_a_crash(home):
    bad = write(home / "broken.db", "this is not sqlite" * 100)
    with pytest.raises(OSError):
        context.scan("agy", bad, None)


def test_agy_in_status_with_a_recorded_conversation(w, home):
    w.start()
    w.add("a", agent="agy")
    sid = str(uuid.uuid4())
    set_session(w, "a", sid)
    assert status_rows(w)["a"].rstrip().endswith("-")
    agy_db(home, sid, [agy_row(33228)])
    assert status_rows(w)["a"].rstrip().endswith("33k 6% 1次")
    assert context.snapshot(w_ensemble(w), w.members(), {})["members"]["a"]["window"] == 512000


def test_agy_conversation_is_found_through_the_process_only_when_deep(w, home, monkeypatch):
    w.start()
    w.add("a", agent="agy")
    sid = str(uuid.uuid4())
    agy_db(home, sid, [agy_row(1000)])
    monkeypatch.setattr(agents, "_agy_conversation", lambda pid: sid if pid == 4242 else None)
    member, info = w.members()["a"], {"foreground": {"pid": 4242}}
    assert context.session_file(member, info) is None
    assert context.session_file(member, info, deep=True).name == f"{sid}.db"


# pi -----------------------------------------------------------------------


def pi_line(role, total=None, model="fake-1", provider="fake"):
    message = {"role": role, "content": [{"type": "text", "text": "好"}]}
    if total is not None:
        message.update(api="openai-completions", provider=provider, model=model,
                       usage={"input": total - 20, "output": 20, "cacheRead": 0, "cacheWrite": 0, "totalTokens": total})
    return json.dumps({"type": "message", "id": "x", "parentId": None, "timestamp": "t", "message": message},
                      separators=(",", ":"), ensure_ascii=False)


def pi_session(home, sid, lines):
    header = json.dumps({"type": "session", "version": 3, "id": sid, "cwd": "/w"})
    return write(home / ".pi" / "agent" / "sessions" / "--w--" / f"2026-12-13T09-31-08-159Z_{sid}.jsonl",
                 "\n".join([header, *lines]) + "\n")


def test_pi_uses_the_last_assistant_totals_and_ignores_other_lines(home):
    path = pi_session(home, str(uuid.uuid4()), [pi_line("user"), pi_line("assistant", 2020), pi_line("user"),
                                                 pi_line("assistant", 6020), pi_line("user")])
    got = context.scan("pi", path, None)
    assert got["tokens"] == 6020 and got["calls"] == 2 and got["model"] == "fake-1"


def test_pi_error_reply_with_zero_total_is_not_a_measurement(home):
    path = pi_session(home, str(uuid.uuid4()), [pi_line("assistant", 8000), pi_line("assistant", 0)])
    assert context.scan("pi", path, None)["tokens"] == 8000
    only = pi_session(home, str(uuid.uuid4()), [pi_line("assistant", 0)])
    assert context.scan("pi", only, None)["tokens"] is None


def test_pi_reads_only_new_lines_and_waits_for_a_half_written_one(home):
    sid = str(uuid.uuid4())
    path = pi_session(home, sid, [pi_line("assistant", 1000)])
    first = context.scan("pi", path, None)
    first["path"] = str(path)
    with open(path, "a") as f:
        f.write(pi_line("assistant", 3000)[:60])
    again = context.scan("pi", path, first)
    assert again["tokens"] == 1000 and again["offset"] == first["offset"]
    with open(path, "a") as f:
        f.write(pi_line("assistant", 3000)[60:] + "\n")
    last = context.scan("pi", path, again | {"path": str(path)})
    assert last["tokens"] == 3000 and last["calls"] == 2


def test_pi_window_comes_from_models_json_and_is_unknown_for_its_own_providers(home, monkeypatch):
    assert context.pi_window("fake", "fake-1") is None
    write(home / ".pi" / "agent" / "models.json", json.dumps(
        {"providers": {"fake": {"models": [{"id": "fake-1", "contextWindow": 100000}]}}}))
    assert context.pi_window("fake", "fake-1") == 100000
    assert context.pi_window("anthropic", "claude-opus-5-5") is None
    path = pi_session(home, str(uuid.uuid4()), [pi_line("assistant", 5000)])
    assert context.scan("pi", path, None)["window"] == 100000
    other = write(home / "elsewhere" / "models.json", json.dumps(
        {"providers": {"fake": {"models": [{"id": "fake-1", "contextWindow": 7}]}}}))
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(other.parent))
    assert context.pi_window("fake", "fake-1") == 7


def test_pi_in_status_found_by_the_recorded_session_id(w, home):
    w.start()
    w.add("p", agent="pi")
    sid = w.members()["p"]["session_id"]
    assert status_rows(w)["p"].rstrip().endswith("-")
    pi_session(home, sid, [pi_line("assistant", 12000), pi_line("assistant", 15000)])
    assert status_rows(w)["p"].rstrip().endswith("15k 2次")


# grok ---------------------------------------------------------------------


def grok_signals(home, sid, used=28537, window=256000, **extra):
    data = {"turnCount": 5, "assistantMessageCount": 7, "compactionCount": 0, "contextWindowUsage": 11,
            "contextTokensUsed": used, "contextWindowTokens": window, **extra}
    return write(home / ".grok" / "sessions" / "%2Fw" / sid / "signals.json", json.dumps(data))


def test_grok_reads_used_tokens_window_and_compactions(home):
    path = grok_signals(home, str(uuid.uuid4()), compactionCount=2)
    got = context.scan("grok", path, None)
    assert got["tokens"] == 28537 and got["window"] == 256000 and got["calls"] == 7 and got["compactions"] == 2


def test_grok_half_written_file_is_reported_as_missing(home):
    path = write(home / "signals.json", '{"contextTokensUsed": 28')
    with pytest.raises(OSError):
        context.scan("grok", path, None)


def test_grok_in_status_and_its_lines_follow_the_window_that_was_read(w, home):
    w.start()
    w.add("g", agent="grok")
    sid = w.members()["g"]["session_id"]
    grok_signals(home, sid, used=150000)
    assert status_rows(w)["g"].rstrip().endswith("150k 59% 7次 !")
    entry = context.snapshot(w_ensemble(w), w.members(), {})["members"]["g"]
    # 窗口取读到的 256000，不是写死的数：50% 和 80%
    assert entry["window"] == 256000 and entry["limit"] == 128000 and entry["limit2"] == 204800
    grok_signals(home, sid, used=150000, window=500000)
    assert context.snapshot(w_ensemble(w), w.members(), {})["members"]["g"]["limit"] == 250000


def w_ensemble(w):
    from ensemble import store
    return store.Ensemble(w.dir)


def test_agents_the_preset_does_not_know_still_show_a_dash(w, home):
    w.start()
    w.add("x", agent="echo -i")
    assert status_rows(w)["x"].rstrip().endswith("-")
