"""ens setup 的测试：HOME 和 Herdr 配置目录都在临时目录里，不碰真实的 ~/.claude、~/.agents、~/.config/herdr-app。"""
import pytest

from ensemble import setup

pytestmark = pytest.mark.usefixtures("fake_machine")


@pytest.fixture
def fake_machine(w, monkeypatch):
    home = w.tmp / "home"
    (home / ".config/herdr-app").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("HERDR_APP_HOME", str(home / ".config/herdr-app"))
    monkeypatch.setenv("PATH", str(w.tmp))  # 没有 claude、codex、herdr-app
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
    monkeypatch.setenv("PATH", str(bin_dir))
    w.ok("setup", term=None)
    assert claude_file(home).is_file()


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
    assert (home / ".config/herdr-app/mods/ensemble/main.js").is_file()


def test_older_file_written_by_setup_is_upgraded_without_force(w, home):
    (home / ".claude").mkdir()
    old = claude_file(home)
    old.parent.mkdir(parents=True)
    old.write_text(f"older text\n{setup.MARKER}\n")
    w.ok("setup", term=None)
    assert "ens guide" in old.read_text()


def test_board_problem_does_not_stop_the_command_files(w, home):
    (home / ".claude").mkdir()
    board = home / ".config/herdr-app/mods/ensemble"
    board.mkdir(parents=True)
    (board / "main.js").write_text("someone else's board")
    code, _, err = w.ens("setup", term=None)
    assert code and "--force" in err and claude_file(home).is_file()


def test_missing_herdr_config_dir_is_reported_but_commands_are_installed(w, home):
    (home / ".claude").mkdir()
    (home / ".config/herdr-app").rmdir()
    code, _, err = w.ens("setup", term=None)
    assert code and "Herdr app" in err and claude_file(home).is_file()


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
