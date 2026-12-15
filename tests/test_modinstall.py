"""安装测试只用临时 Herdr 配置目录和假 herdr-app。"""
from importlib.metadata import version
from pathlib import Path
import sys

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
    app.write_text('#!/bin/sh\nprintf "%s|%s|%s" "$1" "$2" "$#"\necho "invalid mod" >&2\nexit 1\n')
    app.chmod(0o755)
    code, out, err = w.ens("mod", "install", term=None)
    assert code and "invalid mod" in out + err and target.is_dir()
    assert f"check|{target}|2" in out and "已安装到" in out
    assert "已写入的文件保留在原处" in err and str(target) in err
    app.write_text("#!/bin/sh\nexit 0\n")
    assert "通过" in w.ok("mod", "install", term=None)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS system temporary-directory aliases")
def test_macos_system_tmp_alias_is_resolved(w, target, monkeypatch):
    home = target.parents[1]
    if not home.is_relative_to("/private"):
        pytest.skip("temporary home is outside the macOS system temporary directories")
    alias = Path("/") / home.relative_to("/private")
    if alias.parts[1] not in ("var", "tmp") or not alias.samefile(home):
        pytest.skip("no macOS system alias for the temporary home")
    monkeypatch.setenv("HERDR_APP_HOME", str(alias))
    assert str(target) in w.ok("mod", "install", "--dry-run")
    w.ok("mod", "install")
    assert (target / "main.js").is_file()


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


def test_dry_run_skips_the_check_and_does_not_create_files(w, target):
    app = w.tmp / "herdr-app"
    probe = w.tmp / "checked"
    app.write_text(f'#!/bin/sh\n: > "{probe}"\n')
    app.chmod(0o755)
    out = w.ok("mod", "install", "--dry-run")
    assert str(target) in out and "herdr-app check" in out
    assert not probe.exists() and not list(target.parents[1].iterdir())


def test_clean_board_upgrade_uses_receipt_and_backs_up(w, target, monkeypatch):
    import shutil

    from ensemble import modinstall

    source = w.tmp / "source"
    shutil.copytree(SOURCE, source)
    monkeypatch.setattr(modinstall, "_source", lambda: source)
    w.ok("mod", "install")
    original = files(target)
    (source / "main.js").write_text("new version")
    removed = next((source / "assets").iterdir())
    assert removed.is_file()
    removed.unlink()
    (source / "assets/new.txt").write_text("new asset")

    out = w.ok("mod", "install", "--dry-run")
    assert "备份" in out and str(target) in out
    assert files(target) == original and not list(target.parents[1].glob("ensemble-backup-*"))
    w.ok("mod", "install")
    assert (target / "main.js").read_text() == "new version"
    assert (target / "assets/new.txt").is_file() and not (target / "assets" / removed.name).exists()
    backup, = target.parents[1].glob("ensemble-backup-*")
    assert files(backup) == original
    assert "一致" in w.ok("mod", "install")


@pytest.mark.parametrize("extra", ["file", "directory"])
def test_unknown_board_extras_alone_require_force(w, target, extra):
    w.ok("mod", "install")
    path = target / "local"
    if extra == "file":
        path.write_text("mine")
    else:
        path.mkdir()
    code, _, err = w.ens("mod", "install", "--dry-run")
    assert code and "--force" in err and "local" in err
    assert path.exists()
    out = w.ok("mod", "install", "--force", "--dry-run")
    assert "备份" in out and path.exists()


@pytest.mark.parametrize("where", ["root", "mods", "generated", "asset"])
def test_mod_symlinks_are_not_followed_even_with_force(w, target, where):
    outside = w.tmp / "outside"
    outside.mkdir()
    if where == "root":
        target.parent.mkdir()
        path = target
    elif where == "mods":
        path = target.parent
    else:
        w.ok("mod", "install")
        path = target / ("jsconfig.json" if where == "generated" else "assets/link")
    path.symlink_to(outside, target_is_directory=True)
    for args in (("--dry-run",), ("--force",)):
        code, _, err = w.ens("mod", "install", *args)
        assert code and "符号链接" in err and path.is_symlink()
        assert not list(outside.iterdir())


def test_failed_board_replacement_restores_backup(w, target, monkeypatch):
    w.ok("mod", "install")
    old = target / "main.js"
    old.write_text("mine")
    rename = Path.rename

    def fail_staged_rename(self, destination):
        if Path(destination) == target and self.parent.name.startswith(".ensemble-"):
            raise OSError("simulated replacement failure")
        return rename(self, destination)

    with monkeypatch.context() as m:
        m.setattr(Path, "rename", fail_staged_rename)
        code, _, err = w.ens("mod", "install", "--force")
        assert code and "simulated replacement failure" in err
        assert old.read_text() == "mine"
        assert not list(target.parents[1].glob("ensemble-backup-*"))
    w.ok("mod", "install", "--force")
    assert old.read_text() != "mine"


def test_legacy_board_has_to_match_or_be_backed_up(w, target):
    w.ok("mod", "install")
    receipt = target.parents[1] / ".ensemble-mod-install.json"
    receipt.unlink()
    mod = target / "main.js"
    original = mod.read_bytes()
    mod.write_text("legacy version")
    code, _, err = w.ens("mod", "install")
    assert code and "--force" in err and not receipt.exists()

    mod.write_bytes(original)
    inode = mod.stat().st_ino
    w.ok("mod", "install")
    assert receipt.is_file() and mod.stat().st_ino == inode


def test_keep_three_backups_only_after_successful_check(w, target):
    w.ok("mod", "install")
    home = target.parents[1]
    old = [home / f"ensemble-backup-2026010{i}-120000-000000" for i in range(1, 5)]
    for path in reversed(old):
        path.mkdir()
        (path / "main.js").write_text("old")
    manual = home / "ensemble-backup-manual"
    manual.mkdir()
    link = home / "ensemble-backup-20260105-120000-000000"
    link.symlink_to(manual, target_is_directory=True)
    other = home / "ensemble-backup-20260106-120000-000000"
    other.write_text("keep")
    (target / "main.js").write_text("local version")
    preview = w.ok("mod", "install", "--force", "--dry-run")
    assert all(f"将删除 {path}" in preview and path.exists() for path in old[:2])
    app = w.tmp / "herdr-app"
    app.write_text("#!/bin/sh\nexit 1\n")
    app.chmod(0o755)
    assert w.ens("mod", "install", "--force")[0]
    assert all(path.exists() for path in old)
    app.write_text("#!/bin/sh\nexit 0\n")
    out = w.ok("mod", "install")
    assert "最近三份" in out
    assert all(str(path) in out and not path.exists() for path in old[:2])
    assert all(path.exists() for path in old[2:])
    assert manual.is_dir() and link.is_symlink() and other.read_text() == "keep"
    newest, = [path for path in home.glob("ensemble-backup-*") if path not in [*old, manual, link, other]]
    assert (newest / "main.js").read_text() == "local version"
