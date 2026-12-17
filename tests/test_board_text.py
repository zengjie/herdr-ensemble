"""Every screen of the board renders without [object Object], undefined or NaN in its text, and the string table has no
key written twice (a later key silently replaces the earlier one)."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "herdr-mod/mods/ensemble/main.js"


def table_keys(block: str) -> list[str]:
    """Keys at the top level of one language's object literal, skipping strings, templates and nested braces."""
    keys, depth, i, n = [], 0, 0, len(block)
    while i < n:
        c = block[i]
        if c in "\"'`":
            j = i + 1
            while j < n and block[j] != c:
                j += 2 if block[j] == "\\" else 1
            i = j + 1
            continue
        if c in "{[(":
            depth += 1
        elif c in "}])":
            depth -= 1
        elif depth == 0:
            m = re.match(r"(?:^|[\s,])([A-Za-z_]\w*)\s*:", block[i - 1:i + 60] if i else block[:60])
            if m and (i == 0 or block[i - 1] in " \n,"):
                keys.append(m.group(1))
                i += len(m.group(0)) - 1
        i += 1
    return keys


def test_string_table_has_no_repeated_key():
    src = MAIN.read_text(encoding="utf-8")
    start = src.index("const STR = {")
    for lang in ("zh", "en"):
        at = src.index(f"\n  {lang}: {{", start) + len(f"\n  {lang}: {{")
        depth, j = 1, at
        while depth:
            depth += {"{": 1, "}": -1}.get(src[j], 0)
            j += 1
        keys = table_keys(src[at:j - 1])
        repeated = sorted({k for k in keys if keys.count(k) > 1})
        assert not repeated, f"{lang}: {repeated}"


@pytest.mark.parametrize("scenario", ["normal", "needs-user", "finished"])
def test_every_screen_renders_clean_text(tmp_path, scenario):
    if not shutil.which("node"):
        pytest.skip("Node.js is needed for the Herdr board unit test")
    subprocess.run([sys.executable, str(ROOT / "herdr-mod/demo/make_demo.py"), str(tmp_path), "--scenario", scenario, "--lang", "zh"],
                   check=True, capture_output=True, timeout=60)
    d = next(p for p in tmp_path.iterdir() if (p / "ensemble.json").exists())
    env = {**os.environ, "ENSEMBLE_STATE_DIR": str(tmp_path)}
    settings = subprocess.run([sys.executable, "-m", "ensemble", "settings", "--json", "-e", d.name],
                              check=True, capture_output=True, text=True, env=env, timeout=60).stdout
    (tmp_path / "settings-out.json").write_text(settings)
    subprocess.run(["node", Path(__file__).with_name("mod_text.cjs"), str(d), str(tmp_path / "settings-out.json")],
                   check=True, timeout=60)
