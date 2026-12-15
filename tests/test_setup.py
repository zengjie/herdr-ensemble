"""ens setup 的测试：HOME 和 Herdr 配置目录都在临时目录里，不碰真实的 ~/.claude、~/.agents、~/.config/herdr-app。"""
import json

import pytest

from ensemble import setup

pytestmark = pytest.mark.usefixtures("fake_machine")


@pytest.fixture
def fake_machine(w, monkeypatch):
    home = w.tmp / "home"
    (home / ".config/herdr-app").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("HERDR_APP_HOME", str(home / ".config/herdr-app"))
    monkeypatch.setenv("PATH", str(w.tmp))  # 没有 claude、codex、herdr-app，只有 ens
    (w.tmp / "ens").write_text("#!/bin/sh\n")
    (w.tmp / "ens").chmod(0o755)
    for key in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        monkeypatch.delenv(key, raising=False)
    return home


@pytest.fixture
def home(fake_machine):
    return fake_machine


def claude_file(home):
    return home / ".claude/skills/ensemble/SKILL.md"


def codex_file(home):
    return home / ".agents/skills/ensemble/SKILL.md"


def test_skips_agents_that_are_not_installed(w, home):
    out = w.ok("setup", term=None)
    assert "Claude Code：本机没找到，跳过" in out and "Codex：本机没找到，跳过" in out
    assert not (home / ".claude").exists() and not (home / ".agents").exists()
    assert (home / ".config/herdr-app/mods/ensemble/main.js").is_file()  # 看板照常装好


def test_installs_into_each_agent_that_exists(w, home):
    (home / ".claude").mkdir()
    out = w.ok("setup", term=None)
    assert str(claude_file(home)) in out and "/ensemble <task>" in out
    assert "Codex：本机没找到" in out and not codex_file(home).exists()
    (home / ".codex").mkdir()
    out = w.ok("setup", term=None)
    assert str(codex_file(home)) in out and "$ensemble <task>" in out
    assert "已是最新" in out  # 第二次运行，Claude Code 那份没变


def test_claude_file_is_a_short_english_skill_with_arguments(w, home):
    (home / ".claude").mkdir()
    w.ok("setup", term=None)
    text = claude_file(home).read_text()
    assert text.startswith("---\nname: ensemble\n")
    assert "disable-model-invocation: true" in text and "$ARGUMENTS" in text
    for needle in ("ens guide", "--lang zh", "--lang en", "language they write in"):
        assert needle in text
    head = text.split("---\n")[1]
    assert all(line.count(": ") == 1 for line in head.splitlines()), "YAML 头每行只能有一个冒号加空格"
    assert not any(ord(c) > 0x2E7F for c in text), "给 agent 看的文字只写英文"
    assert "ENSEMBLE_LANG" not in text and len(text.splitlines()) < 20


def test_codex_file_has_no_argument_placeholder(w, home):
    (home / ".codex").mkdir()
    w.ok("setup", term=None)
    text = codex_file(home).read_text()
    assert "$ARGUMENTS" not in text and "`$ensemble`" in text and "ens guide" in text


def test_environment_overrides_locate_the_config_dirs(w, home, monkeypatch):
    claude, codex = w.tmp / "elsewhere/claude", w.tmp / "elsewhere/codex"
    claude.mkdir(parents=True)
    codex.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    w.ok("setup", term=None)
    assert (claude / "skills/ensemble/SKILL.md").is_file()
    assert codex_file(home).is_file()  # Codex 的用户级 skill 目录是 ~/.agents/skills，不在 CODEX_HOME 里
    assert not (home / ".claude").exists()


def test_agent_on_path_counts_as_installed(w, home, monkeypatch):
    bin_dir = w.tmp / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude").write_text("#!/bin/sh\n")
    (bin_dir / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{w.tmp}")
    w.ok("setup", term=None)
    assert claude_file(home).is_file()


def test_setup_fails_when_ens_is_not_on_path(w, home, monkeypatch):
    # PATH 上缺少 ens 时，安装在写文件前报告。
    (home / ".claude").mkdir()
    empty = w.tmp / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    code, _, err = w.ens("setup", term=None)
    assert code == 1 and "uv tool install" in err
    assert not claude_file(home).exists()
    assert not (home / ".config/herdr-app/mods").exists()


def test_different_file_is_not_overwritten_without_force(w, home):
    (home / ".claude").mkdir()
    mine = claude_file(home)
    mine.parent.mkdir(parents=True)
    mine.write_text("my own command")
    code, _, err = w.ens("setup", term=None)
    assert code and "--force" in err and str(mine) in err
    assert mine.read_text() == "my own command"
    w.ok("setup", "--force", term=None)
    assert "ens guide" in mine.read_text()
    backup, = mine.parent.glob("SKILL.md-backup-*")
    assert backup.read_text() == "my own command"
    assert (home / ".config/herdr-app/mods/ensemble/main.js").is_file()


def test_clean_skill_upgrade_then_edited_skill_conflicts(w, home, monkeypatch):
    (home / ".claude").mkdir()
    w.ok("setup", term=None)
    skill = claude_file(home)
    original = skill.read_text()
    monkeypatch.setattr(setup, "BODY", setup.BODY + "\nNew instructions.\n")

    out = w.ok("setup", "--dry-run", term=None)
    assert "备份" in out and str(skill) in out and skill.read_text() == original
    w.ok("setup", term=None)
    upgraded = skill.read_text()
    assert "New instructions." in upgraded

    edited = upgraded + "My own instructions.\n"
    skill.write_text(edited)
    for flags in ((), ("--dry-run",)):
        code, _, err = w.ens("setup", *flags, term=None)
        assert code == 1 and "--force" in err
        assert skill.read_text() == edited
    w.ok("setup", "--remove", term=None)
    assert skill.read_text() == edited


def test_legacy_marked_skill_requires_evidence(w, home):
    old = claude_file(home)
    old.parent.mkdir(parents=True)
    edited = f"older text\n{setup.MARKER}\n"
    old.write_text(edited)
    code, _, err = w.ens("setup", term=None)
    assert code == 1 and "--force" in err and old.read_text() == edited

    old.write_text(setup._claude_skill())
    inode = old.stat().st_ino
    w.ok("setup", term=None)
    assert old.stat().st_ino == inode
    assert (old.parent / ".ensemble-install.json").is_file()


def test_board_conflict_stops_commands_and_guards(w, home):
    (home / ".claude").mkdir()
    board = home / ".config/herdr-app/mods/ensemble"
    board.mkdir(parents=True)
    (board / "main.js").write_text("someone else's board")
    code, _, err = w.ens("setup", "--claude-guard", term=None)
    assert code and "--force" in err
    assert not claude_file(home).exists()
    assert not (home / ".claude/settings.json").exists()


def test_missing_herdr_config_dir_is_reported_before_writes(w, home):
    (home / ".claude").mkdir()
    (home / ".config/herdr-app").rmdir()
    for flags in ((), ("--dry-run",)):
        code, _, err = w.ens("setup", *flags, term=None)
        assert code and "Herdr app" in err and not claude_file(home).exists()


def test_preview_is_read_only_and_skips_check(w, home):
    (home / ".claude").mkdir()
    (home / ".codex").mkdir()
    (home / ".gemini/antigravity-cli").mkdir(parents=True)
    app = w.tmp / "herdr-app"
    check_log = w.tmp / "check.log"
    app.write_text(f'#!/bin/sh\nprintf "%s" "$2" > "{check_log}"\n')
    app.chmod(0o755)
    before = set(home.rglob("*"))
    out = w.ok("setup", "--dry-run", "--claude-guard", "--codex-guard")
    assert out.count(str(codex_file(home))) == 1
    for path in (claude_file(home), home / ".claude/settings.json", home / ".codex/hooks.json"):
        assert str(path) in out
    assert "herdr-app check" in out
    assert set(home.rglob("*")) == before and not check_log.exists()

    w.ok("setup", "--claude-guard", "--codex-guard")
    assert check_log.read_text() == str(home / ".config/herdr-app/mods/ensemble")
    out = w.ok("setup", "--remove", "--dry-run")
    assert "将删除" in out and str(claude_file(home)) in out and claude_file(home).exists()


def test_previews_do_not_record_conductor_activity(w, monkeypatch):
    from ensemble import conductor_activity

    def record(terminal):
        pytest.fail(f"Preview tried to record activity for {terminal}")

    monkeypatch.setattr(conductor_activity, "record", record)
    w.ok("setup", "--dry-run")
    w.ok("mod", "install", "--dry-run")
    assert not w.root.exists()


def test_different_skills_cannot_share_a_destination(w, home, monkeypatch):
    (home / ".codex").mkdir()
    (home / ".agents").mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".agents"))
    code, _, err = w.ens("setup", "--force")
    assert code == 1 and "目标路径重叠" in err
    assert not codex_file(home).exists()
    assert not (home / ".config/herdr-app/mods").exists()


def test_guard_conflict_stops_all_writes(w, home):
    (home / ".claude").mkdir()
    settings = home / ".claude/settings.json"
    original = json.dumps({"hooks": {"PreToolUse": [
        {"matcher": "Write", "hooks": [{"type": "command", "command": "ens guard"}]}
    ]}})
    settings.write_text(original)
    for flags in (("--dry-run",), ("--force",)):
        code, _, err = w.ens("setup", "--claude-guard", "--codex-guard", *flags)
        assert code == 1 and str(settings) in err
        assert not claude_file(home).exists()
        assert not (home / ".codex").exists()
        assert not (home / ".config/herdr-app/mods").exists()
        assert settings.read_text() == original

    settings.write_text("{}")
    w.ok("setup", "--claude-guard", "--codex-guard")


def test_setup_refuses_symlinked_config_directory(w, home):
    real = home / "other-config"
    real.mkdir()
    (home / ".claude").symlink_to(real, target_is_directory=True)
    for flags in (("--dry-run",), ("--force",)):
        code, _, err = w.ens("setup", "--claude-guard", *flags)
        assert code == 1 and "符号链接" in err
        assert not list(real.iterdir())
        assert not (home / ".config/herdr-app/mods").exists()


def test_remove_deletes_only_what_setup_wrote(w, home):
    (home / ".claude").mkdir()
    (home / ".codex").mkdir()
    w.ok("setup", term=None)
    codex_file(home).write_text("I rewrote this one")
    (claude_file(home).parent / "notes.md").write_text("mine")
    out = w.ok("setup", "--remove", term=None)
    assert "已删除" in out and not claude_file(home).exists()
    assert (claude_file(home).parent / "notes.md").exists()  # 目录里有别的文件，目录保留
    assert "保留" in out and codex_file(home).read_text() == "I rewrote this one"
    assert (home / ".config/herdr-app/mods/ensemble/main.js").is_file()  # 看板不动


def test_remove_cleans_the_directory_it_made_and_is_repeatable(w, home):
    (home / ".claude").mkdir()
    w.ok("setup", term=None)
    w.ok("setup", "--remove", term=None)
    assert not claude_file(home).parent.exists() and (home / ".claude").is_dir()
    assert "没有" in w.ok("setup", "--remove", term=None)


def test_english_output(w, home):
    (home / ".claude").mkdir()
    out = w.ok("setup", term=None, env={"ENSEMBLE_LANG": "en"})
    assert "wrote" in out and "type /ensemble" in out and "restarted" in out
    assert "Run ens guide and follow it" in out


def test_blocked_state_folder_is_reported_without_a_traceback(monkeypatch, capsys):
    # codex 的 workspace-write 沙箱不让写 ~/.local/state：ens 要说清楚原因和出路，不能只甩出调用栈。
    from ensemble import cli

    def blocked(args):
        raise PermissionError(1, "Operation not permitted", "/state/lock")

    monkeypatch.setenv("ENSEMBLE_LANG", "en")
    parser = cli.build_parser()
    monkeypatch.setattr(cli, "build_parser", lambda: parser)
    args = parser.parse_args(["guide"])
    monkeypatch.setattr(parser, "parse_args", lambda argv=None: type(args)(**{**vars(args), "func": blocked}))
    assert cli.main(["guide"]) == 1
    err = capsys.readouterr().err
    assert "/state/lock" in err and "sandbox" in err and "Traceback" not in err


@pytest.mark.parametrize("flag, filename, matcher", [
    ("--claude-guard", ".claude/settings.json", "^(Edit|Write)$"),
    ("--codex-guard", ".codex/hooks.json", "^apply_patch$"),
])
def test_optional_guard(w, home, flag, filename, matcher):
    settings = home / filename
    settings.parent.mkdir()
    original = {"hooks": {"PreToolUse": [{"matcher": "Write", "hooks": []}]}, "other": True}
    settings.write_text(json.dumps(original))
    w.ok("setup")
    assert json.loads(settings.read_text()) == original
    for _ in range(2):
        w.ok("setup", flag)
        entries = json.loads(settings.read_text())["hooks"]["PreToolUse"]
        assert entries[-1]["matcher"] == matcher
        assert len(entries) == 2 and entries[-1]["hooks"][0]["command"] == "ens guard"
    w.ok("setup", "--remove")
    assert json.loads(settings.read_text()) == original
    for bad in ("{", '{"hooks": []}'):
        settings.write_text(bad)
        assert w.ens("setup", flag)[0] == 1
        assert settings.read_text() == bad


def test_codex_guard_custom_home(w, home, monkeypatch):
    directory = home / "custom"
    monkeypatch.setenv("CODEX_HOME", str(directory))
    settings = directory / "hooks.json"
    w.ok("setup", "--codex-guard")
    assert settings.exists() and not (home / ".claude/settings.json").exists()
    w.ok("setup", "--remove")
    assert not settings.exists()


def test_agy_and_codex_share_one_skill(w, home):
    (home / ".gemini/antigravity-cli").mkdir(parents=True)
    out = w.ok("setup", term=None)
    assert "Antigravity CLI" in out and "/ensemble <task>" in out
    skill = codex_file(home)
    text = skill.read_text()
    assert "`/ensemble`" in text and "`$ensemble`" in text
    (home / ".codex").mkdir()
    out = w.ok("setup", term=None)
    assert "$ensemble <task>" in out and "/ensemble <task>" in out
    assert skill.read_text() == text
    w.ok("setup", "--remove", term=None)
    assert not skill.exists()
