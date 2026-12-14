"""安装测试只用临时 Herdr 配置目录和假 herdr-app。"""
from importlib.metadata import version
from pathlib import Path

import pytest

from ensemble.messages import AGENT_MESSAGES

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "herdr-mod/mods/ensemble"


@pytest.fixture
def target(w, monkeypatch):
    home = w.tmp / "Herdr home"
    home.mkdir()
    monkeypatch.setenv("HERDR_APP_HOME", str(home))
    monkeypatch.setenv("PATH", str(w.tmp))
    for key in ("HC_TERMINAL_ID", "HC_TERMINAL_SOCKET", "HC_SCOPE", "HC_SOCKET"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HC_SESSION", f"test-{w.tmp.name}")
    for key in ("XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(key, str(w.tmp / key))
    return home / "mods/ensemble"


def files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_install_only_runtime_files_and_repeat(w, target):
    assert "未安装" in w.ok("mod", "status", term=None)
    out = w.ok("mod", "install", term=None)
    assert "未检查" in out and "命令面板" in out and "合奏看板" in out
    expected = {k: v for k, v in files(SOURCE).items() if k in ("main.js", "mod.json") or k.startswith("assets/")}
    assert files(target) == expected
    assert "一致" in w.ok("mod", "status", term=None)
    inode = (target / "main.js").stat().st_ino
    w.ok("mod", "install", "--force", term=None)
    assert (target / "main.js").stat().st_ino == inode


def test_changed_added_and_missing_files_are_backed_up(w, target):
    w.ok("mod", "install", term=None)
    original = files(target)
    (target / "main.js").write_text("edited")
    (target / "local.txt").write_text("mine")
    missing = next(name for name in original if name.startswith("assets/"))
    (target / missing).unlink()
    modified = files(target)
    status = w.ok("mod", "status", term=None)
    code, _, err = w.ens("mod", "install", term=None)
    assert code and "--force" in err and "不一致" in status
    for name in ("main.js", "local.txt", missing):
        assert name in err and name in status
    assert files(target) == modified
    out = w.ok("mod", "install", "--force", term=None)
    backup, = (p.parent for p in target.parents[1].rglob("local.txt"))
    assert str(backup) in out and files(backup) == modified and files(target) == original


def test_default_location_and_missing_config(w, target, monkeypatch):
    monkeypatch.delenv("HERDR_APP_HOME")
    monkeypatch.setenv("HOME", str(w.tmp))
    home = w.tmp / ".config/herdr-app"
    code, _, err = w.ens("mod", "install", term=None)
    assert code and "Herdr app" in err and not home.exists()
    home.mkdir(parents=True)
    w.ok("mod", "install", term=None)
    assert (home / "mods/ensemble/main.js").is_file()


def test_check_runs_with_installed_path_and_reports_failure(w, target):
    app = w.tmp / "herdr-app"
    app.write_text('#!/bin/sh\nprintf "%s|%s|%s" "$1" "$2" "$#"\n')
    app.chmod(0o755)
    assert f"check|{target}|2" in w.ok("mod", "install", term=None)
    app.write_text("#!/bin/sh\necho 'invalid mod' >&2\nexit 1\n")
    code, out, err = w.ens("mod", "install", term=None)
    assert code and "invalid mod" in out + err and target.is_dir()


def test_guide_and_version_outside_ensemble(w):
    out = w.ok("guide", term=None)
    guide = (ROOT / "src/ensemble/prompts/conductor.md").read_text()
    assert out.startswith(guide)
    assert "HC_TERMINAL_ID" in out[len(guide):]  # 不在 hc 终端里：说明照常打印，后面接着说为什么开不了场
    assert w.ok("guide", "member", term=None).strip() == (
        AGENT_MESSAGES["guide_member_note"] + "\n" + AGENT_MESSAGES["member_rules"]).strip()
    assert version("herdr-ensemble") in w.ok("--version", term=None)


def test_herdr_generated_files_do_not_require_force(w, target):
    w.ok("mod", "install", term=None)
    for generated in ("gpui-kit.d.ts", "herdr.d.ts", "jsconfig.json"):
        (target / generated).write_text("generated")
    assert "不一致" not in w.ok("mod", "status", term=None)
    w.ok("mod", "install", term=None)
