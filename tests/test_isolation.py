"""测试不能被外面的 git 环境变量和真实 HOME 带偏（提交前钩子里跑 pytest 时曾改坏主仓库的配置）。"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_tests_that_make_repositories_do_not_touch_the_repository_git_points_at(tmp_path):
    guarded = tmp_path / "guarded.git"
    subprocess.run(["git", "init", "-q", "--bare", str(guarded)], check=True)
    before = (guarded / "config").read_text()
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "GIT_DIR": str(guarded), "GIT_INDEX_FILE": str(tmp_path / "index"), "HOME": str(home)}
    env.pop("PYTEST_CURRENT_TEST", None)
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "tests/test_rotate.py::test_worktree_is_handed_over_as_is"],
        cwd=ROOT, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (guarded / "config").read_text() == before
    assert not (guarded / "refs/heads").glob("*") or not list((guarded / "refs/heads").iterdir())
    assert list(home.iterdir()) == [], "测试在 HOME 下留了东西"
