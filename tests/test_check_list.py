"""What goes on the user's check list: --item-later is for optional ideas only, old checks are replaced by the
latest one, decisions go to the conductor, repeated suggestions are merged, the kinds name real devices."""
import json
from pathlib import Path

from ensemble import unverified

FIXTURE = Path(__file__).parent / "data" / "later_items_fixture.json"


def test_item_later_phrase_rule_on_the_fixture():
    # invented items written like the 36 kept in one real ensemble: real-device checks, live-site checks and the
    # conductor's own next steps (misuse) among a few real suggestions
    rows = json.loads(FIXTURE.read_text())
    hits = [r for r in rows if unverified.later_misuse(f"{r['item']} {r['reason']}")]
    false_hits = [r["item"] for r in hits if not r["misuse"]]
    misses = [r["item"] for r in rows if r["misuse"] and not unverified.later_misuse(f"{r['item']} {r['reason']}")]
    assert not false_hits and not misses
    assert len(hits) == sum(r["misuse"] for r in rows) == 27


def test_decisions_and_optional_words_keep_an_item_later():
    f = unverified.later_misuse
    assert f("真实手机上的可读性 用户选定方向后，在真实手机屏上实测") == []
    assert f("长局表现 留作后续体验迭代，线上完整多关实玩") == []
    assert f("a check if needed, on the live site, optional") == []
    assert f("盲测布局 新站点上线后运行模拟盲测") != []  # a program's blind test is not people
    assert f("找陌生玩家盲测 上线后") == []
    assert f("真机 iPhone 触控 最终上线后由用户实听")  # a check of the delivered work


def test_accept_refuses_a_real_device_check_kept_as_later(w):
    w.start()
    dev = w.add("dev")
    w.ok("post", "--task", "E-1", "@conductor [done] x", "--unverified", "真实 iPhone Safari 触控", "--unverified", "第二版配色",
         term=dev)
    code, _, err = w.ens("accept", "E-1", "--item-later", "1=最终上线后在真机 iPhone Safari 实测触控", "--item-later", "2=可选：以后再换配色")
    assert code and "--item-later 1=" in err and "--item-left 1=" in err and "--item-task 1=" in err
    assert w.tasks()["E-1"]["state"] != "accepted"
    w.ok("accept", "E-1", "--item-left", "1=打开 https://example.test/ 3.1 版；在 iPhone Safari 玩第 1 关；通过：触控不漏点",
         "--item-later", "2=可选：以后再换配色")


def test_accept_refuses_a_decision_written_as_a_check(w):
    w.start()
    dev = w.add("dev")
    w.ok("post", "--task", "E-1", "@conductor [done] x", "--unverified", "旧素材是否迁移", term=dev)
    code, _, err = w.ens("accept", "E-1", "--item-left", "1=请用户确认旧素材留在原目录不迁移")
    assert code and "ens ask" in err


class Stub:
    """Just enough of an ensemble for settle: it reads and writes one deliverable record."""

    def __init__(self, data):
        self.data = data

    def _read(self, name, default):
        return self.data

    def _write(self, name, data):
        self.data = data

    def tasks(self):
        return {"tasks": []}

    def posts(self, since):
        return []


def record(release, at):
    return {"where": "https://example.test/", "open": "刷新", "state": f"已上线 {release}：说明", "at": at, "by": "conductor"}


def item(n, reason, at, task="E-1", **extra):
    return {"id": f"U-{n}", "task": task, "item": reason, "reason": reason, "owner": "user", "at": at, "post": n, **extra}


def test_settle_retires_old_checks_without_a_pass_and_asks_the_decisions():
    check = {"open": "https://example.test/ build 3105-50", "do": "在真机 iPhone 玩第 1 关", "pass": "不卡"}
    data = {"current": record("3105-50", "2026-12-19 02:43:05"),
            "history": [record("3105-48", "2026-12-19 00:02:30"), record("3105-49", "2026-12-19 02:23:20")],
            "open_unverified": [
                item(1, "请用户在 3105-39 上线后刷新抽查续局", "2026-12-18 20:00:00"),  # older than the latest two
                item(2, "请用户在设置页抽查安装引导排版", "2026-12-18 21:00:00"),  # no release, kept before 3105-49 came out
                item(3, "请用户确认旧素材留在原目录不迁移", "2026-12-19 02:30:00"),  # a decision
                item(4, "请用户在 3105-49 上线后抽查贴纸撕开手感", "2026-12-19 02:30:00"),  # one of the latest two: stays
                item(5, "打开 3105-50；在真机 iPhone 玩第 1 关；通过：不卡", "2026-12-19 02:43:06", check=check),
            ], "closed_unverified": [], "suggestions": []}
    e = Stub(data)
    lines, asked = unverified.settle_all(e)
    assert [x["id"] for x in e.data["open_unverified"]] == ["U-4", "U-5"]
    assert [x["id"] for x in asked] == ["U-3"]
    closed = {x["id"]: x for x in e.data["closed_unverified"]}
    assert closed["U-1"]["how"] == "replaced" and "3105-50" in closed["U-1"]["evidence"]
    assert closed["U-2"]["how"] == "replaced" and closed["U-3"]["how"] == "decision"
    assert any("U-3" in line for line in lines) and any("U-1" in line and "U-2" in line for line in lines)
    assert unverified.settle_all(e) == ([], [])  # nothing left to change


def test_settle_without_release_numbers_counts_each_record_as_a_release():
    data = {"current": {"where": "w", "open": "o", "state": "第三版", "at": "2026-12-19 03:00:00", "by": "conductor"},
            "history": [{"where": "w", "open": "o", "state": "第二版", "at": "2026-12-19 02:00:00", "by": "conductor"}],
            "open_unverified": [item(1, "请用户在真机 iPhone 验证触控", "2026-12-19 00:30:00"),
                                item(2, "请用户在真机 iPhone 验证触控手感", "2026-12-19 02:30:00")],
            "closed_unverified": [], "suggestions": []}
    e = Stub(data)
    unverified.settle_all(e)
    assert [x["id"] for x in e.data["open_unverified"]] == ["U-2"]


def test_a_check_of_an_older_release_is_replaced_even_when_kept_later_in_the_same_acceptance():
    one, two = item(1, "iPhone 真机 3105-50 触控", "2026-12-19 02:00:00"), item(2, "iPhone 真机 3105-52 触控", "2026-12-19 02:00:00")
    for x in (one, two):
        x["check"] = {"open": "o", "do": "d" * 8, "pass": "ok"}
    e = Stub({"open_unverified": [two, one], "closed_unverified": [], "suggestions": []})
    unverified.settle_all(e)
    assert [x["id"] for x in e.data["open_unverified"]] == ["U-2"]
    assert e.data["closed_unverified"][0]["id"] == "U-1"


def test_suggestions_that_repeat_one_are_merged_and_unowned_items_move_there():
    idea = {"id": "U-1", "task": "E-1", "item": "部署后的线上可玩性验证", "reason": "由独立审阅员验证 3-1 版", "owner": "later"}
    again = {"id": "U-2", "task": "E-2", "item": "部署后的线上可玩性验证", "reason": "由独立审阅员验证 3-2 版", "owner": "later"}
    near = {"id": "U-3", "task": "E-3", "item": "部署后的线上可玩性验证。", "reason": "别的说法", "owner": "later"}
    other = {"id": "U-4", "task": "E-4", "item": "补一套色盲配色", "reason": "可选", "owner": "later"}
    nobody = {"id": "U-5", "task": "E-5", "item": "部署后的线上可玩性验证", "reason": "以前留下的", "at": "2026-12-19 01:00:00"}
    e = Stub({"open_unverified": [nobody], "closed_unverified": [], "suggestions": [idea, again, near, other]})
    lines, _ = unverified.settle_all(e)
    assert [x["id"] for x in e.data["suggestions"]] == ["U-1", "U-4"]
    assert [a["task"] for a in e.data["suggestions"][0]["also"]] == ["E-2", "E-3", "E-5"]
    assert e.data["open_unverified"] == [] and len(lines) == 2


def test_the_kinds_follow_the_device_not_the_word_playtest():
    def kinds(text):
        return unverified.kinds_of({"item": text, "reason": "请用户检查", "owner": "user"})
    assert kinds("real iPhone Safari / Android Chrome touch playtest") == ["iphone", "android"]
    assert kinds("on a real device, a touch playtest") == ["iphone", "android"]
    assert kinds("desktop Safari layout") == []
    assert kinds("blind test with strangers") == ["people"]
    assert kinds("watch real players try level 1") == ["people"]
    assert kinds("simulated blind test by the script") == []
    assert kinds("listen on headphones and speakers") == ["listen"]
    assert kinds("side-by-side with the original game") == ["original"]
    assert kinds("a long session, full playthrough") == ["longplay"]
    assert kinds("refresh and play the latest build") == ["latest"]
    assert kinds("盲测陌生人") == ["people"] and kinds("模拟盲测会话") == []
