"""对 hc 命令行的一层薄封装。ens 只通过这里接触终端。"""
from __future__ import annotations

import json
import os
import sys

from .messages import msg

SEND_TIMEOUT = 90
CONDUCTOR_LABEL = "ensemble.conductor"
_PRESET_APPS = {"claude-code": "claude", "claude": "claude", "codex": "codex",
                "agy": "agy", "antigravity": "agy", "pi": "pi", "grok": "grok"}


def matches_member(info: dict, ensemble: str, name: str, member: dict) -> bool:
    """Check the terminal address, the labels ens assigned, and any known program identity."""
    if info.get("address", member["terminal"]) != member["terminal"]:
        return False
    if member["role"] == "conductor":
        return True  # The conductor brings an existing terminal and has no assigned preset.
    labels = info.get("labels") or {}
    if labels.get("ensemble") != ensemble or labels.get("ensemble.name") != name:
        return False
    agent = member.get("agent")
    if agent not in _PRESET_APPS.values():
        return True
    argv = (info.get("foreground") or {}).get("argv") or []
    apps = ((info.get("status") or {}).get("app"), os.path.basename(argv[0]) if argv else None)
    return all(app not in _PRESET_APPS or _PRESET_APPS[app] == agent for app in apps)


class HcError(Exception):
    def __init__(self, kind: str, message: str, code: int):
        super().__init__(message)
        self.kind, self.message, self.code = kind, message, code


class Hc:
    def __init__(self, binary: str | None = None):
        self.binary = binary or os.environ.get("ENSEMBLE_HC", "hc")

    def _env(self) -> dict:
        # 去掉调用者的终端身份。带着它时，hc send 会把文字包成
        # <hc from="t7">…</hc>，成员会把通知当成那个终端的来信。
        env = dict(os.environ)
        env.pop("HC_TERMINAL_ID", None)
        return env

    def _call(self, args: list[str], timeout: float = 30) -> dict:
        import subprocess  # 用到 hc 时才加载，纯读写看板的命令启动更快

        try:
            r = subprocess.run([self.binary, *args], capture_output=True, text=True, timeout=timeout,
                               env=self._env(), stdin=subprocess.DEVNULL)
        except FileNotFoundError:
            raise HcError("no_hc", msg("hc_missing", self.binary), 127)
        except subprocess.TimeoutExpired:
            raise HcError("timeout", msg("hc_timeout", args[0], timeout), 124)
        if r.returncode != 0:
            kind, message = "failed", (r.stderr or r.stdout).strip()
            try:
                err = json.loads(r.stderr)["error"]
                kind, message = err.get("kind", kind), err.get("message", message)
            except (ValueError, KeyError, TypeError):
                pass
            raise HcError(kind, message, r.returncode)
        try:
            return json.loads(r.stdout) if r.stdout.strip() else {}
        except ValueError:
            return {"raw": r.stdout}

    def get(self, terminal: str) -> dict | None:
        """终端的当前情况；终端不存在时返回 None。"""
        try:
            return self._call(["get", "--json", terminal])
        except HcError as e:
            if e.kind == "not_found" or e.code == 3:
                return None
            raise

    def run(self, *, name: str, parent: str, labels: dict[str, str], cwd: str, argv: list[str]) -> str:
        """在调用者下面启动后台终端，父终端退出后子终端仍然运行。"""
        args = ["run", "--json", "--bg", "--parent", parent, "--outlive-parent", "--no-notify",
                "--name", name, "--cwd", cwd]
        for k, v in labels.items():
            args += ["--label", f"{k}={v}"]
        return self._call([*args, "--", *argv], timeout=60)["address"]

    def label(self, terminal: str, key: str, value: str) -> None:
        """值为空字符串时，hc 会删除这个标签。"""
        self._call(["label", "--json", terminal, f"{key}={value}"])

    def send(self, terminal: str, text: str) -> dict:
        """把文字贴进终端并回车。对方有没写完的草稿时 hc 会等，所以超时放得宽。"""
        try:
            return self._call(["send", "--json", terminal, text], timeout=SEND_TIMEOUT)
        except HcError as err:
            if err.kind == "timeout" or err.code < 0:
                # Killing the CLI cannot tell us whether the server already submitted the text.
                raise HcError("send_uncertain", err.message, err.code) from err
            raise

    def screen(self, terminal: str) -> str:
        """只取当前屏幕。读不到屏幕时不能凭历史内容判断选中项。"""
        view = self._call(["read", "--json", terminal])
        return (view.get("text") or "") if view.get("how") == "screen" else ""

    def keys(self, terminal: str, keys: list[str]) -> None:
        self._call(["keys", "--json", terminal, *keys])

    def kill(self, terminal: str) -> None:
        self._call(["kill", "--json", terminal])

    def rm(self, terminal: str) -> None:
        self._call(["rm", "--json", terminal])

    def events(self, args: list[str]):
        import subprocess

        return subprocess.Popen([sys.executable, "-m", "ensemble.hc", self.binary, "events", "--json", *args],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.PIPE,
                                text=True, env=self._env(), start_new_session=True)


def _run_events(command: list[str]) -> int:
    """Keep the subscription alive only while delivery holds the stdin pipe open."""
    import subprocess
    import threading

    child = subprocess.Popen(command, stdin=subprocess.DEVNULL)

    def on_parent_exit():
        # Read the fd directly so Python can exit even if this thread is blocked.
        os.read(0, 1)
        child.kill()

    try:
        threading.Thread(target=on_parent_exit, daemon=True).start()
        return child.wait()
    finally:
        child.kill()
        child.wait()


if __name__ == "__main__":
    raise SystemExit(_run_events(sys.argv[1:]))
