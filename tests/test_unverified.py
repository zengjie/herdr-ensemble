"""Unverified items in a [done] post and the conductor's decision on each at ens accept."""
import json
from pathlib import Path

from ensemble import store, unverified

DATA = Path(__file__).parent / "data" / "unverified_done_posts.json"


def done(w, term, *extra, text="@conductor [done] 做完了，提交 abc1234"):
    return w.ok("post", "--task", "E-1", text, *extra, term=term)


def decisions(w):
    return json.loads((w.dir / "deliverable.json").read_text())


def test_done_post_stores_the_declared_items_and_a_marked_block(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "真实 iPhone Safari", "--unverified", "线上部署后")
    p = w.board()[-1]
    assert p["unverified"] == ["真实 iPhone Safari", "线上部署后"]
    assert p["text"].endswith("未验证 2 项：\n- 真实 iPhone Safari\n- 线上部署后")


def test_all_verified_is_a_declaration_of_its_own(w):
    w.start()
    term = w.add("dev")
    out = done(w, term, "--all-verified")
    p = w.board()[-1]
    assert p["unverified"] == [] and p["text"].endswith("未验证：无（成员声明没有）")
    assert "没有说" not in out


def test_done_without_either_option_is_posted_and_the_member_is_told_how_to_correct_it(w):
    w.start()
    term = w.add("dev")
    out = done(w, term)
    assert "unverified" not in w.board()[-1]
    assert "--all-verified" in out and "ens post --task E-1" in out


def test_options_are_refused_off_a_done_post_and_together(w):
    w.start()
    term = w.add("dev")
    code, _, err = w.ens("post", "--task", "E-1", "@conductor [checkpoint] x", "--unverified", "a", term=term)
    assert code and "[done]" in err
    code, _, err = w.ens("post", "--task", "E-1", "@conductor [done] x", "--unverified", "a", "--all-verified", term=term)
    assert code and "只能用一个" in err
    code, _, err = w.ens("post", "--task", "E-1", "@conductor [done] x", "--unverified", " ", term=term)
    assert code
    assert w.tasks()["E-1"]["state"] == "claimed"


def test_accept_refuses_until_each_item_has_a_decision_and_prints_the_choices(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "真实 iPhone Safari", "--unverified", "线上部署后")
    code, out, err = w.ens("accept", "E-1")
    assert code and w.tasks()["E-1"]["state"] == "reported"
    assert "1. 真实 iPhone Safari" in err and "2. 线上部署后" in err
    assert "--item-verified 1=" in err and "--item-send 2=E-n" in err and "--item-left 1=" in err
    code, _, err = w.ens("accept", "E-1", "--item-left", "1=在手机上打开 2.3 版看首页；通过：看到完整、不卡")
    assert code and "2. 线上部署后" in err and "1. 真实 iPhone Safari" not in err


def test_each_decision_form_goes_into_the_acceptance_post(w):
    w.start()
    term = w.add("dev")
    w.ok("task", "补验证")
    done(w, term, "--unverified", "页面首页", "--unverified", "线上站点", "--unverified", "真机手感")
    w.give_brief("E-2")
    w.ok("accept", "E-1", "--item-verified", "1=在 ego 里打开首页，看到完整的首屏",
         "--item-send", "2=E-2", "--item-left", "3=在手机上打开 2.3 版摸一下；通过：手感顺")
    t = w.board()[-1]["text"]
    assert "未验证项 1（页面首页）：指挥已验证：在 ego 里打开首页，看到完整的首屏" in t
    assert "未验证项 2（线上站点）：交给 E-2 验证" in t
    assert "未验证项 3（真机手感）：留给用户验证：在手机上打开 2.3 版摸一下；通过：手感顺" in t
    assert w.tasks()["E-1"]["state"] == "accepted"
    left = decisions(w)["open_unverified"]
    # the item sent to E-2 stays open too, owned by E-2, until it is closed with evidence
    assert [(x["id"], x["item"], x["owner"]) for x in left] == [("U-1", "线上站点", "E-2"), ("U-2", "真机手感", "user")]
    assert all(x["task"] == "E-1" for x in left)


def test_bad_decisions_are_refused_and_accept_nothing(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "一项")
    for args, text in [(["--item-send", "1=E-9"], "E-n"), (["--item-send", "1=E-1"], "E-n"),
                       (["--item-verified", "1=好"], "至少"), (["--item-left", "1=短"], "8"),
                       (["--item-left", "2=这一项不存在的说明"], "没有第 2 项"),
                       (["--item-left", "x"], "编号=说明")]:
        code, _, err = w.ens("accept", "E-1", *args)
        assert code and text in err, (args, err)
        assert w.tasks()["E-1"]["state"] == "reported"
    code, _, err = w.ens("accept", "E-1", "--item-left", "1=用户来看一下是否完整", "--item-verified", "1=在浏览器里打开看过")
    assert code and "不止一个决定" in err


def test_decisions_for_a_post_with_nothing_unverified_are_refused(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--all-verified")
    code, _, err = w.ens("accept", "E-1", "--item-left", "1=没有这样的项")
    assert code and "没有未验证项" in err
    out = w.ok("accept", "E-1")
    assert "未验证项" not in out and w.tasks()["E-1"]["state"] == "accepted"


def test_text_fallback_asks_for_the_same_decisions(w):
    w.start()
    term = w.add("dev")
    done(w, term, text="@conductor [done] 做完了。真机、真人、原速等价未验证。其余通过。")
    code, _, err = w.ens("accept", "E-1")
    assert code and "没有结构化清单" in err and "1. 真机、真人、原速等价未验证。\n" in err
    w.ok("accept", "E-1", "--item-left", "1=在手机上打开 2.3 版试一遍；通过：和原速一致")
    assert decisions(w)["open_unverified"][0]["item"] == "真机、真人、原速等价未验证。"


def test_undeclared_without_phrases_is_accepted_with_a_note(w):
    w.start()
    term = w.add("dev")
    done(w, term)
    out = w.ok("accept", "E-1")
    assert "没有声明未验证项" in out


def test_declared_nothing_beats_a_phrase_in_the_text(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--all-verified", text="@conductor [done] 未验证项：无。")
    w.ok("accept", "E-1")


def test_it_works_together_with_opened(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "手机上的首页")
    code, _, err = w.ens("accept", "E-1", "--opened", "在 ego 里打开了线上页，看到完整首页")
    assert code and "手机上的首页" in err
    w.ok("accept", "E-1", "--opened", "在 ego 里打开了线上页，看到完整首页", "--item-left", "1=在手机上打开 2.3 版看一眼首页；通过：看到完整、不卡")
    t = w.board()[-1]
    assert "Opened: 在 ego" in t["text"] and "留给用户验证" in t["text"]


def test_open_items_list_survive_a_deliverable_update_and_close_with_evidence(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "手机上的首页")
    w.ok("accept", "E-1", "--item-left", "1=在手机上打开 2.3 版看一眼首页；通过：看到完整、不卡")
    w.ok("deliverable", "分支 x", "--open", "运行 y", "--state", "已装")
    assert "U-1" in w.ok("unverified") and "手机上的首页" in w.ok("unverified")
    assert "未验证 1 项留着" in w.ok("deliverable")
    code, _, err = w.ens("unverified", "U-1", "看过了")
    assert code
    w.ok("unverified", "U-1", "在 ego 里手机尺寸打开，首页完整")
    assert "没有留着" in w.ok("unverified")
    assert w.board()[-1]["kind"] == "unverified_closed"


def test_only_the_conductor_closes_an_item(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "一项")
    w.ok("accept", "E-1", "--item-left", "1=打开 2.3 版来看一下；通过：看到完整、不卡")
    code, _, err = w.ens("unverified", "U-1", "在浏览器里看过，完整", term=term)
    assert code and "只有指挥" in err


def test_phrase_list_against_samples_of_real_done_posts():
    """The samples are rewritten from real done posts of two ensembles (ids and names invented)."""
    samples = json.loads(DATA.read_text())
    wrong = [(s["text"][:60], len(unverified.scan(s["text"])), s["hits"]) for s in samples
             if bool(unverified.scan(s["text"])) != bool(s["hits"]) and "note" not in s]
    assert not wrong, wrong
    missed = [s["text"][:60] for s in samples if s["hits"] and not unverified.scan(s["text"])]
    assert not missed
    # the known false hits stay documented: a label of the report's method, and a survey quoting a post
    known = [s for s in samples if "note" in s]
    assert len(known) == 2 and all(unverified.scan(s["text"]) for s in known)
    heading = next(s for s in samples if "需注意项" in s["text"])
    assert len(unverified.scan(heading["text"])) == 2


# E-165: checks the user can act on and close; suggestions kept apart ----------------------------------------

ITEMS = Path(__file__).parent / "data" / "user_left_items.json"
CHECK = "打开：https://example.com/app 2.3 版；在 iPhone Safari 里玩完第 1 关；通过：不卡顿，底部按钮不被挡住"


def test_left_items_of_two_real_ensembles_split_into_checks_and_suggestions():
    # every item left for the user in two real ensembles (project names taken out): 60 of 81 are suggestions
    # or follow-ups (paid data, ads, after the user picks a design, once something is built), 21 are checks
    items = json.loads(ITEMS.read_text())
    assert len(items) == 81
    wrong = [x for x in items if unverified.is_later(x) != x["later"]]
    assert not wrong
    assert sum(x["later"] for x in items) == 60


def test_later_words_on_real_phrases():
    for text in ["用户如需后台精确留存与单素材花费数据，可在 Sensor Tower/AppMagic 付费账号中复核目标竞品",
                 "用户选定 Top 2-3 题材后，在 AppLovin/Meta/TikTok 投放小预算试玩/视频素材做 CTR/CPI 与首关理解率 A/B 实测",
                 "用户在接入第 2,038 关（31 色）真实关卡文件后复测 OKLCH 色盘区分度",
                 "请用户在新项目后续迭代中实点验证减动开关与关尾两段轻点快进",
                 "if the user wants exact retention data, check the paid dashboard", "run ad tests once the art is chosen"]:
        assert unverified.later_words(text), text
    for text in ["请用户在 2694-46 上线后，于每日一撕局内使用道具或救场通关，确认评级与非 PURE 标记符合预期",
                 "用户在真机 iPhone Safari 中实测触控手感与屏外进出动效", "play the later levels on a real phone",
                 "请用户在设置页抽查安装引导排版（组件单测已覆盖）"]:
        assert not unverified.later_words(text), text


def test_parse_check():
    assert unverified.parse_check(CHECK) == {"open": "https://example.com/app 2.3 版", "do": "在 iPhone Safari 里玩完第 1 关",
                                             "pass": "不卡顿，底部按钮不被挡住"}
    assert unverified.parse_check("play level 1 on an iPhone; pass: no stutter")["pass"] == "no stutter"
    assert unverified.parse_check("看一下首页")["pass"] == ""


def test_item_left_needs_steps_a_pass_and_something_to_open(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "真机 iPhone Safari")
    code, _, err = w.ens("accept", "E-1", "--item-left", "1=请用户在手机上看一眼首页")
    assert code and "通过：看到什么算通过" in err and "例如：--item-left 1=" in err
    code, _, err = w.ens("accept", "E-1", "--item-left", "1=在 iPhone 上看一眼首页；通过：首页完整")
    assert code and "没写打开什么" in err
    w.ok("deliverable", "https://example.com/app", "--open", "手机浏览器打开 https://example.com/app", "--state", "2.3 已上线")
    w.ok("accept", "E-1", "--item-left", "1=在 iPhone 上看一眼首页；通过：首页完整")
    item = decisions(w)["open_unverified"][0]
    assert item["check"] == {"open": "", "do": "在 iPhone 上看一眼首页", "pass": "首页完整"}
    out = w.ok("unverified")
    assert "做：在 iPhone 上看一眼首页" in out and "打开：手机浏览器打开 https://example.com/app" in out and "通过：首页完整" in out


def test_a_suggestion_is_refused_as_a_check_and_kept_apart_with_item_later(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "付费后台精确留存", "--unverified", "真机 iPhone")
    code, _, err = w.ens("accept", "E-1", "--item-left", "1=用户如需留存数据，可在付费账号中复核；通过：数据一致",
                         "--item-left", "2=" + CHECK)
    assert code and "读起来是建议或以后的事" in err and "--item-later 1=" in err
    code, _, err = w.ens("accept", "E-1")
    assert "--item-later 1=" in err
    w.ok("accept", "E-1", "--item-later", "1=用户如需精确留存，可在付费后台复核", "--item-left", "2=" + CHECK)
    data = decisions(w)
    assert [x["id"] for x in data["open_unverified"]] == ["U-2"]
    assert [(x["id"], x["owner"]) for x in data["suggestions"]] == [("U-1", "later")]
    assert "记成建议，不算等用户处理" in w.board()[-1]["text"]
    out = w.ok("unverified")
    assert "建议和以后可做的 1 条" in out and "留给用户验证的 1 项" in out


def test_settle_moves_items_kept_before_to_suggestions(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "a")
    w.ok("accept", "E-1", "--item-left", "1=" + CHECK)
    data = decisions(w)
    data["open_unverified"] += [
        {"id": "U-7", "task": "E-1", "item": "买量 CTR", "reason": "用户选定题材后在 Meta 投放测 CTR", "owner": "user", "at": "2026-12-01 00:00:00"},
        {"id": "U-8", "task": "E-1", "item": "设置页排版", "reason": "请用户在设置页抽查安装引导排版", "owner": "user", "at": "2026-12-01 00:00:00"}]
    (w.dir / "deliverable.json").write_text(json.dumps(data, ensure_ascii=False))
    from ensemble import store

    e = store.find(w.dir.name, None)
    with e.lock():
        lines = unverified.settle(e)
    assert any("挪进「建议」" in x and "U-7" in x for x in lines)
    data = decisions(w)
    assert [x["id"] for x in data["open_unverified"]] == ["U-1", "U-8"]
    assert data["suggestions"][0]["id"] == "U-7"


def test_the_user_closes_checks_from_the_board(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "首页", "--unverified", "设置页", "--unverified", "结算页", "--unverified", "商店页")
    pages = ["首页", "设置页", "结算页", "商店页"]
    w.ok("accept", "E-1", *[x for n, page in enumerate(pages, 1)
                            for x in ("--item-left", f"{n}=打开 2.3 版的{page}；通过：{page}完整")])
    assert [x["id"] for x in decisions(w)["open_unverified"]] == ["U-1", "U-2", "U-3", "U-4"]
    # looked, fine
    user = ("-e", w.dir.name)
    w.ok("unverified", "U-1", "--user", *user, term=None)
    p = w.board()[-1]
    assert p["agent"] == "user" and p["kind"] == "unverified_user" and p["how"] == "user_ok" and p["mentions"] == []
    w.ok("unverified", "U-1", "--user", *user, term=None)  # the board may send twice
    # something is wrong: the user's words go to the conductor as a mention
    w.ok("unverified", "U-2", "--user", "--problem", "设置页按钮被刘海挡住了", *user, term=None)
    p = w.board()[-1]
    assert p["how"] == "user_problem" and p["mentions"] == ["conductor"] and "设置页按钮被刘海挡住了" in p["text"]
    closed = {x["id"]: x for x in decisions(w)["closed_unverified"]}
    assert closed["U-1"]["how"] == "user_ok" and closed["U-2"]["words"] == "设置页按钮被刘海挡住了"
    # members and the conductor cannot click for the user
    code, _, err = w.ens("unverified", "U-3", "--user", term=term)
    assert code and "不能替用户点" in err
    code, _, err = w.ens("unverified", "U-3", "--problem", "x", *user, term=None)
    assert code and "写法" in err
    # none of these need checking: all closed, recorded as the user's decision
    w.ok("unverified", "--all", "--user", *user, term=None)
    assert decisions(w)["open_unverified"] == []
    said = json.loads((w.dir / "said.json").read_text())["entries"][-1]
    assert said["kind"] == "decision" and said["by"] == "user" and "U-3, U-4" in said["quote"]
    code, _, err = w.ens("unverified", "U-9", "--user", *user, term=None)
    assert code and "没有留给用户验证的 U-9" in err


def test_board_check_buttons(tmp_path):
    import subprocess

    subprocess.run(["node", Path(__file__).with_name("mod_checks.cjs"), tmp_path], check=True, timeout=10)


def test_item_later_refuses_a_decision_unless_it_names_an_open_question(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "Human Gate 用户明确拍板认可")
    code, _, err = w.ens("accept", "E-1", "--item-later", "1=待用户拍板认可后再标记完成")
    assert code and "ens ask" in err and "Q-n" in err
    w.ok("ask", "是否通过这一关？", "--option", "通过", "--option", "不通过")
    code, _, err = w.ens("accept", "E-1", "--item-later", "1=待用户拍板认可后再标记完成")
    assert code and "ens ask" in err
    w.ok("accept", "E-1", "--item-later", "1=待 Q-1 回答后再标记完成")
    assert [x["id"] for x in decisions(w)["suggestions"]] == ["U-1"]


def test_item_later_refuses_the_conductors_own_next_step_even_when_it_says_the_user_decides(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "实际渲染与浏览器视觉对齐")
    for text in ("将在 V2 与 V3 实施中逐项核验", "待 V1 工单启动后由成员实跑出图"):
        code, _, err = w.ens("accept", "E-1", "--item-later", f"1={text}")
        assert code and "--item-task" in err, text


def test_item_send_refuses_a_task_nobody_has_taken(w):
    w.start()
    term = w.add("dev")
    w.ok("task", "未派出的任务")
    done(w, term, "--unverified", "线上站点")
    code, _, err = w.ens("accept", "E-1", "--item-send", "1=E-2")
    assert code and "E-2" in err and "没有任务说明" in err


def test_an_item_the_follow_up_task_lists_again_goes_back_to_the_user(w):
    w.start()
    first = w.add("dev")
    w.add("dev2")
    done(w, first, "--unverified", "线上站点")
    w.ok("accept", "E-1", "--item-send", "1=E-2")
    assert decisions(w)["open_unverified"][0]["owner"] == "E-2"
    second = w.members()["dev2"]["terminal"]
    w.ok("post", "--task", "E-2", "@conductor [done] 做了", "--unverified", "线上站点", term=second)
    w.ok("accept", "E-2", "--item-left", "1=" + CHECK)
    items = decisions(w)["open_unverified"]
    assert [(x["id"], x["owner"]) for x in items] == [("U-1", "user")]


def test_the_scribe_folds_suggestions_of_one_kind_and_retires_passed_next_steps(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--all-verified")
    w.ok("accept", "E-1")
    data = {}
    ideas = [
        {"id": "U-1", "task": "E-9", "post": 1, "owner": "later", "item": "真实移动设备 Safari/Chrome 触控与音频", "reason": "后续由用户真机实测"},
        {"id": "U-2", "task": "E-9", "post": 1, "owner": "later", "item": "真实手机硬件触控热区、安全区", "reason": "后续用户真机实测"},
        {"id": "U-3", "task": "E-9", "post": 1, "owner": "later", "item": "买量渠道 CTR 数据", "reason": "后续投放阶段可选实验"},
        {"id": "U-4", "task": "E-9", "post": 1, "owner": "later", "item": "未执行构建与测试", "reason": "待 V1 获批后再在实施阶段执行"},
        {"id": "U-5", "task": "E-9", "post": 1, "owner": "later", "item": "是否启动重构", "reason": "待用户拍板后再做"},
    ]
    (w.dir / "deliverable.json").write_text(json.dumps({**data, "suggestions": ideas}))
    e = store.Ensemble(w.dir)
    with e.lock():
        lines, _ = unverified.settle_all(e)
    left = decisions(w)["suggestions"]
    assert [x["id"] for x in left] == ["U-1", "U-3", "U-5"]
    assert [a["id"] for a in left[0]["also"]] == ["U-2"]
    assert any("U-4" in x for x in lines)
    assert [x["how"] for x in decisions(w)["closed_unverified"] if x["id"] == "U-4"] == ["step_passed"]


def test_item_later_judges_the_conductors_text_not_words_in_the_members_item(w):
    # real cases: 1213 E-201 (the item says "以用户决定开头"), 1217 11:16 / 12:05 / 13:12 / 17:21 (items name a real device or the live site)
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "新对话第一条是否以用户决定开头", "--unverified", "真机 iPhone Safari 上玩完第 1 关",
         "--unverified", "线上部署后看一眼首页")
    w.ok("accept", "E-1", "--item-later", "1=E-185 for the 4f3b 11:56 shift stays open for the next review",
         "--item-later", "2=下个版本的审阅里顺带留意", "--item-later", "3=后续版本再看首页的加载速度")
    assert len(decisions(w)["suggestions"]) == 3


def test_item_later_still_refuses_the_conductors_own_words_that_wait_for_the_user_or_name_a_check(w):
    w.start()
    term = w.add("dev")
    done(w, term, "--unverified", "新对话第一条是否以用户决定开头")
    code, _, err = w.ens("accept", "E-1", "--item-later", "1=待用户拍板后再改")
    assert code and "ens ask" in err
    code, _, err = w.ens("accept", "E-1", "--item-later", "1=用户在真机 iPhone 上看一遍")
    assert code and "--item-left" in err
