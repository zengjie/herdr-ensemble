import fcntl
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    """早于所有 fixture 记录进程状态，包括其他 fixture 依赖的 monkeypatch。"""
    from ensemble import store

    clocks = {name: getattr(time, name) for name in ("sleep", "time", "monotonic")}
    item._process_state = dict(os.environ), clocks, store.state_root()


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item):
    """等 fixture 还原后再检查。环境变量只报名字。"""
    from ensemble import store

    yield
    before, clocks, root = item._process_state
    changed = [f"time.{name}" for name, fn in clocks.items() if getattr(time, name) is not fn]
    changed.extend(sorted(name for name in before.keys() | os.environ.keys()
                          if name != "PYTEST_CURRENT_TEST" and before.get(name) != os.environ.get(name)))
    if store.state_root() != root:
        changed.append("store.state_root()")
    if changed:
        pytest.fail("测试结束后未还原：" + ", ".join(changed))


@pytest.fixture(autouse=True)
def isolated_git_and_home(monkeypatch, tmp_path_factory):
    """Git 运行钩子时会设置 GIT_DIR 等变量；测试里的 git init、git worktree 会因此打到真仓库上。
    清掉它们，并把 HOME 指到临时目录，测试不会在真实的 ~ 下留东西。"""
    for name in subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True).stdout.split():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


@pytest.fixture(autouse=True)
def chinese_output(monkeypatch):
    monkeypatch.setenv("ENSEMBLE_LANG", "zh")


@pytest.fixture(autouse=True)
def no_network_probe(monkeypatch):
    """场记的恢复探测默认「连不上」，测试不碰网络；要测恢复的测试自己换成假的。"""
    from ensemble import model_check

    monkeypatch.setattr(model_check, "probe_host", lambda host, timeout=5.0: False)


FAKE_HC = Path(__file__).parent / "fake_hc.py"


class World:
    """一个测试用的小环境：独立的状态根目录、一个假 hc、以及以某个终端身份运行 ens 的办法。"""

    def __init__(self, tmp_path, monkeypatch, capsys):
        self.tmp = tmp_path
        self.monkeypatch = monkeypatch
        self.capsys = capsys
        self.root = tmp_path / "state"
        self.hc_state = tmp_path / "hc.json"
        self.hc_state.write_text(json.dumps({"terminals": {
            "t1": {"address": "t1", "state": "live", "status": {"app": "claude-code", "state": "working"},
                   "turn": 3, "records": {}, "labels": {}},
        }, "calls": [], "next": 100, "initial_status": None}))
        self.hc_bin = tmp_path / "hc"
        self.hc_bin.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE_HC} \"$@\"\n")
        self.hc_bin.chmod(self.hc_bin.stat().st_mode | stat.S_IEXEC)
        self.workdir = tmp_path / "work"
        self.workdir.mkdir()
        monkeypatch.setenv("ENSEMBLE_STATE_DIR", str(self.root))
        monkeypatch.setenv("ENSEMBLE_HC", str(self.hc_bin))
        monkeypatch.setenv("FAKE_HC_STATE", str(self.hc_state))
        monkeypatch.setenv("ENSEMBLE_NO_DELIVERY", "1")
        monkeypatch.setenv("ENSEMBLE_TRUST_WAIT", "0")
        monkeypatch.setenv("ENSEMBLE_MODEL_WAIT", "0")
        monkeypatch.delenv("ENSEMBLE_ID", raising=False)
        monkeypatch.delenv("HC_TERMINAL_ID", raising=False)
        monkeypatch.chdir(self.workdir)

    # 运行 ens ------------------------------------------------------------
    def ens(self, *argv, term="t1", stdin=None, env=None):
        """以终端 term 的身份在进程内运行 ens，返回 (退出码, 标准输出, 标准错误)。"""
        from ensemble import cli

        if argv[:1] == ("new",) and not any(str(a).startswith(("--request", "--done-when", "--left-out")) for a in argv):
            argv += ("--request", "Fix it", "--done-when", "Tests pass", "--left-out", "nothing")
        with self.monkeypatch.context() as m:
            if term is None:
                m.delenv("HC_TERMINAL_ID", raising=False)
            else:
                m.setenv("HC_TERMINAL_ID", term)
            for k, v in (env or {}).items():
                m.setenv(k, v)
            if stdin is not None:
                m.setattr(sys, "stdin", io.StringIO(stdin))
            self.capsys.readouterr()
            try:
                code = cli.main([str(a) for a in argv])
            except SystemExit as e:  # argparse 的用法错误
                code = e.code
            out = self.capsys.readouterr()
        return code or 0, out.out, out.err

    def ok(self, *argv, **kw):
        code, out, err = self.ens(*argv, **kw)
        assert code == 0, f"ens {' '.join(map(str, argv))} 失败: {err}"
        return out

    def said(self, words, kind="decision"):
        """Record what the user said with `ens said` and return the --user-accepted source for it."""
        self.ok("said", "--kind", kind, words)
        return f"said:{json.loads((self.dir / 'said.json').read_text())['entries'][-1]['n']}"

    # 状态目录 ------------------------------------------------------------
    @property
    def dir(self):
        dirs = [d for d in self.root.iterdir() if (d / "ensemble.json").exists()]
        assert len(dirs) == 1, dirs
        return dirs[0]

    def board(self):
        p = self.dir / "board.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []

    def members(self):
        return json.loads((self.dir / "members.json").read_text())["members"]

    def tasks(self):
        return {t["id"]: t for t in json.loads((self.dir / "tasks.json").read_text())["tasks"]}

    # 假 hc --------------------------------------------------------------
    def hc(self):
        return json.loads(self.hc_state.read_text())

    def hc_edit(self, fn):
        # fake_hc.py 连 get 都会写回调用记录，两边必须锁住整个读改写过程。
        with open(str(self.hc_state) + ".lock", "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            st = self.hc()
            fn(st)
            tmp = Path(str(self.hc_state) + ".tmp")
            tmp.write_text(json.dumps(st))
            tmp.replace(self.hc_state)

    def calls(self, cmd):
        return [c for c in self.hc()["calls"] if c["argv"][0] == cmd]

    def set_status(self, term, state, turn=None):
        def edit(st):
            st["terminals"][term]["status"] = None if state is None else {"app": "x", "state": state}
            if turn is not None:
                st["terminals"][term]["turn"] = turn
        self.hc_edit(edit)

    # 常用开场 ------------------------------------------------------------
    def start(self, title="测试合奏"):
        self.ok("new", title)
        return self

    def give_brief(self, task_id, seq=1):
        """让任务看起来已派出去（有任务说明）：--item-send 不接受没有说明的任务。"""
        path = self.dir / "tasks.json"
        data = json.loads(path.read_text())
        for t in data["tasks"]:
            if t["id"] == task_id:
                t["brief_seq"] = seq
        path.write_text(json.dumps(data))

    def add(self, name, agent="claude", brief="实现 x", **kw):
        """请一位成员入场，返回它的终端地址。"""
        args = ["add", name, "--agent", agent]
        for k, v in kw.items():
            args += [f"--{k.replace('_', '-')}", v]
        self.ok(*args, brief)
        return self.members()[name]["terminal"]


@pytest.fixture
def w(tmp_path, monkeypatch, capsys):
    # 快速验收的拒绝只在 test_nudges.py 里测；其余测试一交付就验收，不该被它挡住。
    monkeypatch.setenv("ENSEMBLE_FAST_ACCEPT_SECONDS", "0")
    return World(tmp_path, monkeypatch, capsys)


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    """在 pytest 创建临时目录工厂前，为本轮测试分配独立目录，只清理自己建的目录。"""
    config._process_marker = uuid.uuid4().hex
    env = pytest.MonkeyPatch()
    env.setenv("ENSEMBLE_PYTEST_RUN", config._process_marker)
    config.add_cleanup(env.undo)
    if config.option.basetemp is None:
        root = tempfile.mkdtemp(prefix="ensemble-pytest-")
        config.option.basetemp = root
        config.add_cleanup(lambda: shutil.rmtree(root))


@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session, exitstatus):
    """检查当场测试的子进程，连已被系统接管的孤儿也能认出来。

    用 pytest-xdist 并行跑时，测试都在工作进程里跑，每个工作进程有自己的标记，各自检查自己的子进程，
    查到的残留经 workeroutput 交给主进程（见 pytest_testnodedown）。主进程只调度、不跑测试，
    它的子进程就是还没退出的工作进程，所以主进程不再查，只报告工作进程交回来的结果。
    """
    if session.config.pluginmanager.get_plugin("dsession") is not None:
        leaked = getattr(session.config, "_leaked_children", [])
        if leaked:
            _report_leak(session, "\n".join(leaked))
        return
    marker = f"ENSEMBLE_PYTEST_RUN={session.config._process_marker}"
    with subprocess.Popen(["ps", "eww", "-U", str(os.getuid()), "-o", "pid=,ppid=,command="],
                          stdout=subprocess.PIPE, text=True, errors="replace") as ps:
        rows = ps.communicate()[0].splitlines()
    if ps.returncode:
        pytest.exit("无法检查测试留下的子进程：ps 执行失败", returncode=pytest.ExitCode.TESTS_FAILED)

    children = {os.getpid()}
    processes = {}
    for row in rows:
        pid, parent, *words = row.split()
        pid, parent = int(pid), int(parent)
        if pid not in (os.getpid(), ps.pid):
            processes[pid] = parent
            if marker in words:
                children.add(pid)
    while True:
        descendants = children | {pid for pid, parent in processes.items() if parent in children}
        if descendants == children:
            break
        children = descendants
    children.remove(os.getpid())
    # Pool 的资源跟踪进程通常等解释器退出才收尾。只有它还活着时，
    # 提前关闭并等待它，免得有泄漏的其他子进程还握着它的管道。
    tracker = sys.modules.get("multiprocessing.resource_tracker")
    if tracker and children == {tracker._resource_tracker._pid}:
        tracker._resource_tracker._stop()
        children.clear()
    if children:
        # 第二次只取命令行，避免把测试进程的环境变量打印到日志。
        pids = ",".join(map(str, sorted(children)))
        commands = subprocess.run(["ps", "-ww", "-p", pids, "-o", "pid=,command="],
                                  capture_output=True, text=True, errors="replace").stdout.strip()
        text = commands or f"进程号 {pids}（检查命令行前已退出）"
        workeroutput = getattr(session.config, "workeroutput", None)
        if workeroutput is not None:  # xdist 的工作进程：交给主进程报告
            workeroutput["leaked_children"] = text
        _report_leak(session, text)


def _report_leak(session, text):
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter:
        reporter.write_sep("=", "测试留下了子进程")
        reporter.write_line(text)
    else:
        print(f"测试留下了子进程\n{text}", file=sys.stderr)
    session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error):
    """xdist 的主进程收到工作进程结束的消息：记下它查到的残留子进程，会话结束时一起报告。"""
    leaked = getattr(node, "workeroutput", {}).get("leaked_children")
    if leaked:
        config = node.config
        config._leaked_children = getattr(config, "_leaked_children", []) + [leaked]
