"""The board reloads its posts correctly when two reloads overlap (an answer sent from the board and the folder watch)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest


def test_overlapping_reloads_keep_reading_new_posts(tmp_path):
    if not shutil.which("node"):
        pytest.skip("Node.js is needed for the Herdr board unit test")
    d = tmp_path / "0101-0000-abcd"
    d.mkdir()
    (d / "ensemble.json").write_text(json.dumps({"id": d.name, "title": "测试", "space": "spcA", "lang": "zh", "ended": False,
                                                 "created": "2026-01-01 00:00:00", "cwd": "/work",
                                                 "scope": {"goal": "做游戏", "request": "做游戏", "done_when": "能玩", "left_out": "nothing"}}))
    (d / "members.json").write_text(json.dumps({"members": {"conductor": {"terminal": "t1", "role": "conductor"}}}))
    (d / "tasks.json").write_text(json.dumps({"next": 1, "tasks": []}))
    subprocess.run(["node", Path(__file__).with_name("mod_reload.cjs"), str(tmp_path)], check=True, timeout=20)
