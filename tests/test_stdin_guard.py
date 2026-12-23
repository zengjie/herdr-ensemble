"""No ens command may wait forever on stdin: terminals are refused, pipes have a deadline, --task rejects a brief."""
import os
import sys
import threading
import time

import pytest

from ensemble import ops
from ensemble.store import EnsembleError


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setenv("ENSEMBLE_STDIN_WAIT", "0.3")


class Fd:
    """A stand-in for sys.stdin backed by a real descriptor."""
    encoding = "utf-8"

    def __init__(self, fd):
        self._fd = fd

    def fileno(self):
        return self._fd


def pipe(monkeypatch):
    r, w = os.pipe()
    monkeypatch.setattr(sys, "stdin", Fd(r))
    return r, w


def test_silent_pipe_fails_with_a_message_instead_of_waiting(quick, monkeypatch):
    r, w = pipe(monkeypatch)
    try:
        start = time.time()
        with pytest.raises(EnsembleError) as err:
            ops.read_stdin("brief")
        assert time.time() - start < 3
        assert "nothing arrived on stdin" in str(err.value) or "标准输入没有任何内容" in str(err.value)
    finally:
        os.close(r), os.close(w)


def test_pipe_that_sends_data_but_never_closes_is_not_used(quick, monkeypatch):
    r, w = pipe(monkeypatch)
    try:
        os.write(w, b"half a brief")
        with pytest.raises(EnsembleError) as err:
            ops.read_stdin("text")
        assert "没有结束" in str(err.value) or "without ending" in str(err.value)
    finally:
        os.close(r), os.close(w)


def test_slow_but_closing_writer_is_read_in_full(quick, monkeypatch):
    r, w = pipe(monkeypatch)

    def writer():
        os.write(w, "你好".encode())
        time.sleep(0.1)
        os.write(w, b" world")
        os.close(w)

    threading.Thread(target=writer).start()
    try:
        assert ops.read_stdin() == "你好 world"
    finally:
        os.close(r)


def test_terminal_is_refused_at_once(monkeypatch):
    master, slave = os.openpty()
    monkeypatch.setattr(sys, "stdin", Fd(slave))
    try:
        start = time.time()
        with pytest.raises(EnsembleError) as err:
            ops.read_stdin("brief")
        assert time.time() - start < 1
        assert "E-n" in str(err.value)
    finally:
        os.close(master), os.close(slave)


def test_add_with_task_text_fails_before_reading_stdin(w, monkeypatch):
    w.start()
    r, wr = pipe(monkeypatch)  # a pipe that never closes: reading it would hang
    monkeypatch.setenv("ENSEMBLE_STDIN_WAIT", "30")
    brief = "You are final-polish. Review the board and finish everything."
    try:
        start = time.time()
        code, _, err = w.ens("add", "final-polish", "--workspace", "inherit", "--role", "build", "--task", brief)
        assert code != 0 and time.time() - start < 5
        assert "looks like a brief" in err or "像是任务说明" in err
        assert "ens add" in err and "E-12" in err
        code, _, err = w.ens("assign", "dev", "--task", "dev")
        assert code != 0 and ("E-12" in err) and "ens assign" in err
    finally:
        os.close(r), os.close(wr)


def test_add_without_a_brief_on_a_silent_pipe_creates_nothing(w, monkeypatch, quick):
    w.start()
    r, wr = pipe(monkeypatch)
    try:
        code, _, err = w.ens("add", "dev", "--role", "build")
        assert code != 0 and ("no brief was received" in err or "没有收到任务说明" in err)
        assert "dev" not in w.members()
    finally:
        os.close(r), os.close(wr)


def test_add_checks_the_scope_before_reading_stdin(w, monkeypatch):
    # a missing name check runs before the brief is read
    w.start()
    r, wr = pipe(monkeypatch)
    monkeypatch.setenv("ENSEMBLE_STDIN_WAIT", "30")
    try:
        start = time.time()
        code, _, err = w.ens("add", "conductor", "--role", "build")
        assert code != 0 and time.time() - start < 5
    finally:
        os.close(r), os.close(wr)


def test_a_brief_written_as_an_option_is_told_where_it_goes(w):
    w.start()
    code, _, err = w.ens("add", "dev", "--role", "build", "--brief", "do x")
    assert code != 0 and ("brief is not an option" in err or "任务说明不是选项" in err) and 'ens add' in err


def test_a_brief_the_shell_changed_is_refused_on_the_command_line_but_not_from_a_heredoc(w):
    """Backticks inside double quotes: the shell ran `image-generator` and left two spaces (a real brief, 12-18)."""
    w.start()
    changed = "生图优先调用  子代理，或先读  使用图片网关生图"
    code, _, err = w.ens("add", "art", "--role", "build", changed)
    assert code and "被 shell 改过" in err and "<<'EOF'" in err and "调用  子代理" in err
    assert "art" not in w.members() and not w.tasks()
    for text in ["写 `` 里的文件", "zsh: command not found: image-generator", "edit the  file"]:
        code, _, err = w.ens("add", "art", "--role", "build", text)
        assert code and "被 shell 改过" in err, text
    w.ok("add", "art", "--role", "build", "-", stdin=changed + "\n")
    assert w.board()[-1]["text"].endswith(changed)
    w.ok("add", "doc", "--role", "build", "Quote the error “command not found: ens” in the notes. ```sh\nls\n```")
    w.ok("post", "--task", "E-2", "@conductor [done] noted", "--all-verified", term=w.members()["doc"]["terminal"])
    w.ok("accept", "E-2")
    code, _, err = w.ens("assign", "doc", changed)
    assert code and "被 shell 改过" in err and "E-3" not in w.tasks()
