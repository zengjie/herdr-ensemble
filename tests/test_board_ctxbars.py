"""看板成员小块上的上下文进度条：数据来自真实测量代码写出的 context.json（codex 和 claude 各一位成员），不是手写字段。"""
import json
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from ensemble import delivery, store
from ensemble.hc import Hc

from test_context import assistant, catalog, claude_session, codex_count, home, write  # noqa: F401


def test_member_chips_draw_the_bar_from_real_context_json(w, home, monkeypatch):  # noqa: F811
    if not shutil.which("node"):
        pytest.skip("Node.js is needed for the Herdr board unit test")
    monkeypatch.delenv("ENSEMBLE_CONTEXT_LIMIT", raising=False)
    catalog(home, {"claude-test": 1_000_000})
    w.start()
    w.add("cx", agent="codex")
    w.add("cl")
    members = json.loads((w.dir / "members.json").read_text())
    sid = str(uuid.uuid4())
    write(home / ".codex" / "sessions" / "2026" / "12" / "17" / f"rollout-2026-12-17T10-00-00-{sid}.jsonl",
          [codex_count(76000)])
    members["members"]["cx"]["session_id"] = sid
    (w.dir / "members.json").write_text(json.dumps(members))
    claude_session(home, members["members"]["cl"]["session_id"], [assistant("m1", (1, 160000, 0))])
    delivery.Delivery(store.Ensemble(w.dir), Hc()).check_context(0)
    data = json.loads((w.dir / "context.json").read_text())
    assert data["members"]["cx"]["window"] == 475000 and data["members"]["cl"]["window"] == 1_000_000
    roster = {n: members["members"][n] for n in ("cx", "cl")}
    subprocess.run(["node", Path(__file__).with_name("mod_ctxbars.cjs"), w.dir / "context.json", json.dumps(roster)],
                   check=True, timeout=10)
