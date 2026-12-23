"""A defect someone saw is not an unverified item; kept items name an owner, repeat items merge, close in bulk."""
import json
import time
from pathlib import Path

import pytest

from ensemble import store, unverified

DATA = Path(__file__).parent / "data" / "defect_posts.json"


def done(w, term, *extra, text="@conductor [done] 做完了，提交 abc1234"):
    return w.ok("post", "--task", "E-1", text, *extra, term=term)


def kept(w):
    return json.loads((w.dir / "deliverable.json").read_text())


def test_declared_defect_blocks_accept_until_a_fix_task_is_made_in_the_same_command(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--defect", "练习页报 choose is not defined", "--unverified", "真机")
    p = w.board()[-1]
    assert p["defects"] == ["练习页报 choose is not defined"]
    assert "发现缺陷 1 项：\n- 练习页报 choose is not defined" in p["text"]
    code, _, err = w.ens("accept", "E-1", "--item-left", "1=在手机上打开 2.3 版看一遍；通过：看到完整、不卡")
    assert code and "D1. 练习页报 choose is not defined" in err and "--defect-task 1=" in err
    assert w.tasks()["E-1"]["state"] == "reported" and "E-2" not in w.tasks()
    out = w.ok("accept", "E-1", "--item-left", "1=在手机上打开 2.3 版看一遍；通过：看到完整、不卡",
               "--defect-task", "1=修复练习页 choose 未定义，复测教学入口")
    new = w.tasks()["E-2"]
    assert new["title"] == "修复练习页 choose 未定义，复测教学入口" and new["state"] == "open"
    assert "新建了 E-2" in out
    assert "缺陷 1（练习页报 choose is not defined）：新建 E-2 修复" in w.board()[-1]["text"]


def test_a_defect_found_in_the_text_can_be_sent_or_called_not_a_defect(w):
    w.start()
    term = w.add("dev")
    w.ok("task", "下一版修复")
    done(w, term, "--all-verified", text="@conductor [done] 结论：FAIL，线上点「三关练习」报 `choose is not defined`。")
    code, _, err = w.ens("accept", "E-1")
    assert code and "从正文里找出来的" in err
    code, _, err = w.ens("accept", "E-1", "--defect-not", "1=太短")
    assert code and "12" in err
    w.ok("accept", "E-1", "--defect-send", "1=E-2")
    assert "交给 E-2 修复" in w.board()[-1]["text"]


def test_a_reviewer_post_on_the_task_after_the_done_post_counts(w):
    w.start()
    dev = w.add("dev")
    rev = w.add("rev", brief="审阅 E-1")
    done(w, dev, "--all-verified")
    w.ok("post", "--task", "E-1", "@conductor 审阅：设置页点开就报 TypeError，页面白屏。", term=rev)
    code, _, err = w.ens("accept", "E-1")
    assert code and "TypeError" in err
    w.ok("accept", "E-1", "--defect-not", "1=审阅用的是旧缓存，强制刷新后正常，见 #9")
    assert "指挥判断不是缺陷" in w.board()[-1]["text"]


def test_an_unverified_item_that_reads_like_a_defect_is_not_left_for_the_user(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "新号首通流程（受三关练习 choose is not defined 阻断）")
    code, _, err = w.ens("accept", "E-1")
    assert code and "不能留给用户" in err and "--item-left 1=" not in err
    code, _, err = w.ens("accept", "E-1", "--item-left", "1=请用户修复后复测首通")
    assert code and "读起来是发现的缺陷" in err
    w.ok("accept", "E-1", "--item-task", "1=修复三关练习的 choose 并复测新号首通")
    assert w.tasks()["E-2"]["state"] == "open"
    assert kept(w)["open_unverified"][0]["owner"] == "E-2"


def test_item_send_d1_uses_the_task_made_for_a_defect(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--defect", "第 1 关报错", "--unverified", "第 1 关首通（被上面的报错挡住）")
    w.ok("accept", "E-1", "--defect-task", "1=修第 1 关报错并复测首通", "--item-send", "1=D1")
    assert kept(w)["open_unverified"][0]["owner"] == "E-2"
    code, _, err = w.ens("accept", "E-1", "--item-send", "1=D2")
    assert code


def test_left_items_must_say_who_does_what(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "长局后段帧率")
    code, _, err = w.ens("accept", "E-1", "--item-left", "1=留待日常实玩观察")
    assert code and "通过：看到什么算通过" in err
    w.ok("accept", "E-1", "--item-left", "1=在安卓手机上打开 2.3 版玩到第 5 关；通过：不卡顿")
    item = kept(w)["open_unverified"][0]
    assert item["owner"] == "user" and unverified.owner_of(item) == "user"


def test_the_same_item_for_a_later_release_merges_into_the_open_one(w):
    w.start()
    dev = w.add("dev")
    done(w, dev, "--unverified", "Android 和 iOS 真机实测 3105-37 帧率与发热")
    w.ok("accept", "E-1", "--item-left", "1=在手机上实测 3105-37 帧率与发热；通过：不掉帧、不烫")
    two = w.add("dev2", brief="下一版")
    w.ok("post", "--task", "E-2", "@conductor [done] 下一版", "--unverified", "Android/iOS 真机实测 3105-38 帧率与发热", term=two)
    w.ok("accept", "E-2", "--item-left", "1=在手机上实测 3105-38 帧率与发热；通过：不掉帧、不烫")
    data = kept(w)
    assert [x["id"] for x in data["open_unverified"]] == ["U-1"]
    assert data["open_unverified"][0]["also"][0]["task"] == "E-2"
    assert "并进 U-1" in w.board()[-1]["text"]
    assert "之后又出现在：E-2" in w.ok("unverified")


def test_naming_the_earlier_item_merges_it(w):
    w.start()
    dev = w.add("dev")
    done(w, dev, "--unverified", "弱网切关")
    w.ok("accept", "E-1", "--item-left", "1=在弱网下打开 2.3 版切关；通过：不卡住")
    two = w.add("dev2", brief="下一版")
    w.ok("post", "--task", "E-2", "@conductor [done] x", "--unverified", "同 U-1：慢网络下换关", term=two)
    w.ok("accept", "E-2", "--item-left", "1=在慢网络下打开 2.3 版换关试一次；通过：不卡住")
    assert len(kept(w)["open_unverified"]) == 1


def test_close_several_items_with_one_piece_of_evidence(w):
    w.start()
    dev = w.add("dev")
    done(w, dev, "--unverified", "首页", "--unverified", "设置页", "--unverified", "结算页")
    w.ok("accept", "E-1", "--item-left", "1=在手机上打开 2.3 版看首页；通过：看到完整、不卡", "--item-left", "2=在手机上打开 2.3 版看设置页；通过：看到完整、不卡", "--item-left", "3=在手机上打开 2.3 版看结算页；通过：看到完整、不卡")
    w.ok("unverified", "U-1,U-2", "在 ego 手机尺寸打开两页，都完整")
    post = w.board()[-1]
    assert post["kind"] == "unverified_closed" and post["closed"] == ["U-1", "U-2"]
    assert [x["id"] for x in kept(w)["open_unverified"]] == ["U-3"]
    w.ok("unverified", "--task", "E-1", "在 ego 手机尺寸打开结算页，完整")
    assert "没有留着" in w.ok("unverified")
    code, _, err = w.ens("unverified", "U-9", "在 ego 里看过了这一页")
    assert code and "没有 U-9" in err
    code, _, err = w.ens("unverified", "U-1", "U-2")
    assert code


def test_items_close_themselves_when_their_follow_up_task_is_accepted(w):
    w.start()
    dev = w.add("dev")
    w.ok("task", "复测线上")
    done(w, dev, "--unverified", "线上站点")
    w.give_brief("E-2")
    w.ok("accept", "E-1", "--item-send", "1=E-2")
    assert [x["id"] for x in kept(w)["open_unverified"]] == ["U-1"]
    e = store.Ensemble(w.dir)
    assert not unverified.check_followups(e, time.time())  # E-2 not accepted yet
    two = w.add("dev2", brief="复测", task="E-2")
    w.ok("post", "--task", "E-2", "@conductor [done] 复测了", "--all-verified", term=two)
    w.ok("accept", "E-2")
    data = kept(w)
    assert data["open_unverified"] == []
    closed = data["closed_unverified"][-1]
    assert closed["id"] == "U-1" and closed["how"] == "followup" and "E-2" in closed["evidence"]
    assert "U-1 关闭" in w.board()[-1]["text"] and "跟进任务 E-2 已验收" in w.board()[-1]["text"]


def _legacy(w, items):
    """Write open items the way older ens versions kept them: no owner, a reason in free text."""
    path = w.dir / "deliverable.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    data["open_unverified"] = items
    path.write_text(json.dumps(data, ensure_ascii=False))


def test_an_item_blocked_by_a_defect_closes_when_the_fix_task_is_accepted(w):
    """The case of U-60: kept before the defect rule, then fixed by a task whose brief quotes the error."""
    w.start()
    dev = w.add("dev")
    done(w, dev, "--all-verified")
    w.ok("accept", "E-1")
    _legacy(w, [{"id": "U-60", "at": "2026-12-18 15:41:00", "task": "E-1", "post": w.board()[-2]["seq"],
                 "item": "新号首通流程（受三关练习 choose is not defined 阻断）",
                 "reason": "新号首通受 choose is not defined 阻断，修复后复测"},
                {"id": "U-61", "at": "2026-12-18 15:41:00", "task": "E-1", "post": 1,
                 "item": "弱网切关", "reason": "请用户在弱网下切关"}])
    fix = w.add("fixer", brief="修三关练习报 `choose is not defined`，见 #2")
    w.ok("post", "--task", "E-2", "@conductor [done] 修好了", "--all-verified", term=fix)
    w.ok("accept", "E-2")
    data = kept(w)
    assert [x["id"] for x in data["open_unverified"]] == ["U-61"]
    closed = data["closed_unverified"][-1]
    assert closed["id"] == "U-60" and closed["how"] == "fixed"
    assert "修复任务 E-2 已验收" in closed["evidence"] and "choose is not defined" in closed["evidence"]


def test_a_brief_naming_the_item_closes_it_once_accepted_and_the_scribe_settles_old_state(w):
    w.start()
    dev = w.add("dev")
    done(w, dev, "--all-verified")
    w.ok("accept", "E-1")
    w.add("rev", brief="在 ego 手机尺寸复测 U-7 的设置页")
    _legacy(w, [{"id": "U-7", "at": "2026-12-18 10:00:00", "task": "E-1", "post": 1,
                 "item": "设置页", "reason": "留待复测"}])
    tasks = json.loads((w.dir / "tasks.json").read_text())
    next(t for t in tasks["tasks"] if t["id"] == "E-2")["state"] = "accepted"
    (w.dir / "tasks.json").write_text(json.dumps(tasks))
    e = store.Ensemble(w.dir)
    assert unverified.check_followups(e, time.time())
    post = w.board()[-1]
    assert post["kind"] == "unverified_settled" and post["mentions"] == []
    assert "U-7 关闭" in post["text"] and "E-2 已验收" in post["text"]
    assert not unverified.check_followups(e, time.time())  # nothing left to change


def test_kinds_of_real_items():
    def kinds(item, reason, owner="user"):
        return unverified.kinds_of({"item": item, "reason": reason, "owner": owner})
    assert kinds("真机 iPhone Safari 视听与触感", "请用户在真机 Safari 打开 3105-34") == ["iphone", "listen"]
    assert kinds("Android 真机画面", "请用户在 Android 真机确认") == ["android"]
    assert kinds("手机真机触屏操作与真人手感", "请用户在真机体验") == ["iphone", "android"]
    assert kinds("与原作同屏同速对照", "请用户对照原作实录") == ["original"]
    assert kinds("陌生真人玩家盲测", "请用户找陌生玩家试玩") == ["people"]
    assert kinds("其余主线逐关通关", "请用户在长程游玩中抽检") == ["longplay"]
    assert kinds("合入后线上页面", "3105-40 上线后复核，也请用户刷新查看") == ["latest"]
    assert kinds("真机 iPhone 观感", "请用户在方案落地后于真机核验") == []  # a decision first
    assert kinds("真机 iPhone 观感", "交给 E-9", owner="E-9") == []  # not the user's
    assert kinds("线上服务端 409 冲突", "请用户在部署后看日志") == []
    assert unverified.release_of({"item": "刷新到 3105-39/40", "reason": "目录 2026-12-18-x，3105-45 上线后"}) == "3105-45"


def test_a_newer_item_of_a_kind_replaces_the_older_ones(w):
    w.start()
    dev = w.add("dev")
    done(w, dev, "--unverified", "真机 iPhone Safari 画面与触感", "--unverified", "设置页排版")
    w.ok("accept", "E-1", "--item-left", "1=请用户在 iPhone 真机 Safari 打开 3105-37 体验；通过：看到完整、不卡",
         "--item-left", "2=打开 3105-37 的设置页看排版；通过：不重叠")
    two = w.add("dev2", brief="下一版")
    w.ok("post", "--task", "E-2", "@conductor [done] 下一版", "--unverified", "物理 iPhone 上的画面与帧率", term=two)
    w.ok("accept", "E-2", "--item-left", "1=请用户刷新 iPhone 到 3105-38 看画面和帧率；通过：画面完整、不掉帧")
    data = kept(w)
    assert [x["id"] for x in data["open_unverified"]] == ["U-2", "U-3"]
    new = data["open_unverified"][1]
    assert new["kinds"] == ["iphone"] and new["release"] == "3105-38" and new["replaces"] == ["U-1"]
    old = data["closed_unverified"][-1]
    assert old["id"] == "U-1" and old["how"] == "replaced" and old["replaced_by"] == ["U-3"]
    assert "U-3（真机 iPhone（Safari、已装的 PWA））取代同类较旧的 1 项：U-1" in w.board()[-1]["text"]
    out = w.ok("unverified")
    assert "- U-3（E-2，没验证的：物理 iPhone 上的画面与帧率）做：请用户刷新 iPhone 到 3105-38 看画面和帧率［真机 iPhone（Safari、已装的 PWA）］" in out
    assert "U-1" not in out  # replaced: only the steps of the latest release are shown
    assert "U-2" in out  # an item of no kind stays as it is


def test_a_note_that_only_tells_the_user_is_not_an_action(w):
    w.start()
    dev = w.add("dev")
    done(w, dev, "--unverified", "原作同屏原速对照", "--unverified", "第三方销量估算误差")
    for note in ["1=留待里程碑发版集中复核，请用户知悉", "1=已告知用户，后续里程碑再看", "1=结论仅供用户参考，不用另做什么",
                 "1=For the user's information: milestone review later", "1=the user has been informed"]:
        code, _, err = w.ens("accept", "E-1", "--item-left", note, "--item-left", "2=在手机上打开报告 docs/report.md 看第 3 节；通过：读得懂")
        assert code and "只是告诉用户一声" in err, note
    w.ok("accept", "E-1", "--item-left", "1=告知用户：请用户在手机上打开 2.3 版和原作并排各玩第 1 关；通过：节奏一样",
         "--item-left", "2=打开 docs/report.md 读第 3 节的误差说明；通过：知道误差多大")


def test_defect_phrases_negated_or_conditional_are_not_hits():
    for text in ["全流程 0 `console.error` / `error` / `unhandledrejection`。", "三关练习零报错可玩", "控制台无报错",
                 "no errors in the console", "支持 WebGL2 不可用降级阻断", "附 3 条次级非阻断观察", "未报错，页面正常",
                 "报错、中断、弹窗或对局结束时取消", "the build is error-free"]:
        assert not unverified.defect_lines(text), text
    for text in ["点「三关练习」立即报错", "触发阻断报错 `choose is not defined`", "0 tests passed, 3 errors",
                 "页面阻断，无法进入第 2 关"]:
        assert unverified.defect_lines(text), text


def test_a_negated_bug_or_a_description_of_a_check_is_not_a_hit():
    """E-175 accept: "都不是 bug" and the description of what the scribe check looks for were taken as defects."""
    for text in ["任务 2、3 查过，都不是 bug，没改代码，证据在附件：", "I looked, it is not a bug", "this isn't a bug",
                 "no bug found", "没有 bug", "查了一遍，并非缺陷 bug",
                 "场记每分钟查每位 agent：Claude/Codex 对话记录最后一条是 API 报错、agy 日志里最后一次请求失败，满 5 分钟",
                 "The check flags a transcript whose last entry is an API error",
                 "Scribe detects an API error in the log", "N 比档位自带的少会报错", "对不存在的编号报错",
                 "报错里会直接告诉正确命令", "codex 应报错让用户去终端选"]:
        assert not unverified.defect_lines(text), text
    for text in ["检测到 API 报错", "第 3 项报错", "这是个 bug", "Opening it gives an API error", "点开后报错"]:
        assert unverified.defect_lines(text), text


def test_defect_option_rules_on_post(w):
    w.start()
    dev = w.add("dev")
    code, _, err = w.ens("post", "@conductor 看到一个报错", "--defect", "报错", term=dev)
    assert code and "--task" in err
    code, _, err = w.ens("post", "--task", "E-1", "看到", "--defect", "报错")
    assert code and "直接建任务" in err


def test_defect_phrases_against_samples_of_real_posts():
    """Rewritten from 56 member posts of a real ensemble (ids, names and build numbers invented)."""
    samples = json.loads(DATA.read_text())
    wrong = [(s["text"][:60], s["defect"]) for s in samples
             if bool(unverified.defect_lines(s["text"])) != s["defect"] and "note" not in s]
    assert not wrong, wrong
    known = [s for s in samples if "note" in s]
    assert len(known) == 7 and all(bool(unverified.defect_lines(s["text"])) != s["defect"] for s in known)
    for text, hit in [("Opening settings throws TypeError: x is undefined", True),
                      ("0 errors, no crash, console clean", False),
                      ("The tests FAIL on main", True), ("the failed-state banner shows", False),
                      ("控制台 0 报错，WebGL 错误码为 0", False), ("首页点开白屏", True)]:
        assert bool(unverified.defect_lines(text)) == hit, text


# Sentences from four done posts that each made `ens accept` refuse, though they report success.
REPORTED_SUCCESS = [
    "其余 4 槽保持稳定收货，全程 298 帧采样 `emptyTrayThrowViolations === 0`，0 控制台报错。",
    "0 控制台报错。",
    "0 控制台/页面报错。",
    "0 控制台、页面报错。",
    "3. 本地集成包第 1 关实拍复验（见附件 2 张截图 `e299-stage1-throw-1.png`、`e299-stage1-throw-2.png`）：",
    "附件 2 张实拍图（`verify-63-throw-1.png`、`verify-63-throw-2.png`）经 `read_file` 复核：无双水平线错位与底部空隙。",
    "探测通过则撤掉用户那一行，并给最后一轮以模型报错结束且仍空闲的 agent 点名一次；"
    "已自己接着干或正在工作的不发，同一次报错只发一次。",
]
STILL_DEFECTS = [
    "第 0 关报错。",
    "0 号槽报错。",
    "0 控制台/页面报错之后又见控制台报错 TypeError。",
    "控制台报错 TypeError",
    "第 0 控制台、页面报错。",
    "打开页面后控制台报错。",
    "见截图 shot-1.png，页面报错。",
    "login.js throws on an empty name.",
    "页面报错见shot.png",
    "最后一轮测试报错。",
    "同一个报错又出现了。",
]


@pytest.mark.parametrize("line", REPORTED_SUCCESS)
def test_a_sentence_that_reports_success_is_not_a_defect(line):
    assert unverified.defect_lines(line) == []


@pytest.mark.parametrize("line", STILL_DEFECTS)
def test_a_real_defect_next_to_those_words_still_counts(line):
    assert unverified.defect_lines(line) == [line]


# The change lists of two done posts that each made `ens accept` refuse (shortened): they describe a rule.
CHANGE_LISTS = [
    "改动：\n- 0 和「报错」之间允许写出错位置（控制台、页面）；「第 0 关报错」「0 号槽报错」仍算缺陷。",
    "改动：\n- 令牌刷新不再算恢复。\n- agy 最后一次失败不到 10 分钟（还在快速重试）时，探测主机连得上也不撤那一行。",
    "改了什么（两份对等）：\n1. 页面报错时弹一行提示。\n  失败的请求重发一次。",
    "**Changes:**\n\n* a broken file is skipped with an error",
    "改动：登录失败后页面报错的原因写进提示里",
]


@pytest.mark.parametrize("text", CHANGE_LISTS)
def test_the_change_list_of_a_done_post_describes_a_rule(text):
    assert unverified.defect_lines("@conductor [done] 可合入。\n" + text.replace("\n\n", "\n")) == []


def test_a_defect_outside_the_change_list_or_seen_inside_it_still_counts():
    post = "改动：\n- 加了重试。\n发现缺陷 1 项：\n- 第 2 关报错。\n\n- 首页白屏。"
    assert unverified.defect_lines(post) == ["发现缺陷 1 项：", "第 2 关报错。", "首页白屏。"]
    for line in ["复测发现设置页报错。", "提交按钮仍然报错。", "the upload still fails with an error"]:
        assert unverified.defect_lines("改动：\n- " + line) == [line], line
    assert unverified.defect_lines("页面报错。\n改动：\n- 无") == ["页面报错。"]


def test_a_test_failing_after_the_fix_is_undone_is_not_a_defect():
    """E-206: #1711 proved its new test with 「把 watch.py 的改动临时撤掉，新测试失败」; ens accept took it as a defect.
    #1701's failures happened in a real run, so they stay."""
    for text in ["检查：uv run pytest -q -n auto 1239 个通过；把 watch.py 的改动临时撤掉，新测试失败。",
                 "去掉修复后，新加的 3 个测试失败。", "撤销这次改动，新测试会失败（2 个）。", "把改动还原，用例 test_x 失败，说明测得到",
                 "Reverting the fix makes the new test fail.", "With the fix reverted, the new tests fail (2 failed).",
                 "The new test fails without the fix.", "把补丁注释掉再跑，测试失败 2 个"]:
        assert not unverified.defect_lines(text), text
    for text in ["测试：整套 `uv run pytest -q -n auto`：1226 过，4 个失败（见未验证项），单独重跑过。",
                 "回退到旧版本后部署失败。", "撤掉改动后页面报错", "测试通过；另外 3 个用例失败"]:
        assert unverified.defect_lines(text), text


def test_a_sentence_saying_what_the_program_prints_on_error_is_not_a_defect():
    """E-209: #1731 said 「ens board --tail / -n 报错时直接打印 ens read --since N」 about a new error text; ens accept took it as a defect."""
    for text in ["同时 ens board --tail / -n 报错时直接打印 ens read --since N，没有加 board 选项。",
                 "命令报错时给出可复制的命令"]:
        assert not unverified.defect_lines(text), text
    for text in ["运行时报错 TypeError", "控制台报错 TypeError: x is not defined", "点开设置页报错，页面白屏"]:
        assert unverified.defect_lines(text), text
