#!/usr/bin/env python3
"""测试用的假 hc。

只实现 ens 用到的几个子命令。终端的状态放在环境变量 FAKE_HC_STATE 指向的
JSON 文件里，测试直接改这个文件来模拟 agent 的状态变化；每次调用都记进
calls，测试据此检查 ens 到底执行了什么。
"""
import fcntl
import json
import os
import sys
import time

STATE = os.environ["FAKE_HC_STATE"]


def fail(kind, message, code):
    print(json.dumps({"error": {"kind": kind, "message": message, "hint": ""}}), file=sys.stderr)
    sys.exit(code)


def main():
    argv = sys.argv[1:]
    cmd = argv[0]
    send_timeout = None
    if cmd == "events":
        # 假 hc 不产生事件，投递进程靠定时检查发现变化
        while True:
            time.sleep(1)
    with open(STATE + ".lock", "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        with open(STATE) as f:
            st = json.load(f)
        st["calls"].append({"argv": argv, "has_terminal_env": "HC_TERMINAL_ID" in os.environ})
        out, err = None, None
        terms = st["terminals"]
        if cmd == "run":
            if st.get("fail_run"):
                err = ("spawn_failed", "fake spawn failure", 1)
            else:
                rest = argv[1:]
                program = rest[rest.index("--") + 1:]
                opts = rest[:rest.index("--")]
                st["next"] += 1
                addr = f"t{st['next']}"
                labels = {}
                name = cwd = None
                for i, a in enumerate(opts):
                    if a == "--label":
                        k, v = opts[i + 1].split("=", 1)
                        labels[k] = v
                    if a == "--name":
                        name = opts[i + 1]
                    if a == "--cwd":
                        cwd = opts[i + 1]
                terms[addr] = {"address": addr, "name": name, "cwd": cwd, "labels": labels, "argv": program,
                               "screen": st.pop("screen", None), "state": "live", "status": st.get("initial_status"), "turn": 0,
                               "records": st.get("initial_records", {}), "foreground": st.get("foreground", {})}
                # run_exits：新终端的程序刚起来就退出（比如 codex 恢复会话时报错），只作用于下一次 run
                if exited := st.pop("run_exits", None):
                    terms[addr].update(state="finished", exit_code=exited["exit_code"], screen=exited["screen"])
                out = {"address": addr, "name": name, "state": "live", "turn": 0}
        elif cmd in ("get", "label", "send", "read", "keys", "kill", "rm"):
            target = [a for a in argv[1:] if not a.startswith("--")][0]
            t = terms.get(target)
            if t is None:
                err = ("not_found", f"no terminal {target}", 3)
            elif cmd == "get":
                out = t
            elif cmd == "label":
                if st.get("fail_label"):
                    err = ("label_failed", "fake label failure", 1)
                else:
                    key, value = argv[-1].split("=", 1)
                    if value:
                        t["labels"][key] = value
                    else:
                        t["labels"].pop(key, None)
                    out = t
            elif cmd == "send":
                state = (t.get("status") or {}).get("state")
                if t["state"] != "live":
                    err = ("finished", f"{target} has finished", 11)
                elif state == "blocked":
                    err = ("blocked", f"{target} is blocked", 9)
                else:
                    send_timeout = st.get("send_timeout", {}).pop(target, None)
                    if send_timeout == "processed":
                        t["turn"] += 1
                        t["status"]["state"] = "done"
                    # send_unstarted：这个终端接下来几次 send 报 started=false，模拟字进了侧栏、没开始回合
                    unstarted = st.get("send_unstarted", {})
                    started = not unstarted.get(target)
                    if not started:
                        unstarted[target] -= 1
                    out = {"started": started, "status": state, "turn": t.get("turn", 0)}
            elif cmd == "read":
                app = (t.get("status") or {}).get("app")
                screens = {
                    "claude-code": ["❯ No, exit", "❯ Yes, I trust this folder"],
                    "antigravity": ["> Yes, I trust this folder", "> No, exit"],
                    "pi": ["→ Trust\n   Trust parent folder (/tmp)"],
                }
                screen = screens[app][int(t.get("down", False))] if app in screens else (
                    "  Trust this folder?\n› 1. Trust and continue\n  2. Back to Agent Command Center")
                out = {"how": "screen", "complete": True, "text": t["screen"] if t.get("screen") is not None else st.get("screen", screen)}
            elif cmd == "keys":
                keys = argv[argv.index(target) + 1:]
                claude = (t.get("status") or {}).get("app") == "claude-code"
                if keys == ["down"]:
                    t["down"] = True
                elif not st.get("keys_stuck"):
                    sequence = (["down"] if t.pop("down", False) else []) + keys
                    denied = (claude and sequence == ["enter"]) or sequence == st.get("decline_keys")
                    if denied:
                        t["state"] = "finished"
                    t["status"] = None if denied else {"state": "working"}
                    t["records"] = {}
                out = {"sent": keys}
            elif cmd == "kill":
                t["state"] = "finished"
                out = {"killed": target}
            elif cmd == "rm":
                del terms[target]
                out = {"removed": target}
        else:
            err = ("usage", f"fake hc: unknown command {cmd}", 2)
        # 先写临时文件再改名：测试不拿锁直接读这个文件，不能让它读到写了一半的内容
        with open(STATE + ".tmp", "w") as f:
            json.dump(st, f)
        os.replace(STATE + ".tmp", STATE)
    if err:
        fail(*err)
    if send_timeout:
        # The caller can time out both before and after the server processes a send.
        time.sleep(10)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
