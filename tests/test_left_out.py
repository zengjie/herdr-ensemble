"""指挥写的「不做的部分」要用户同意才生效。"""
from ensemble import ops, store

SCOPE = ("--request", "Make a snake game like the classic one", "--done-when", "Playable")


def scope(w):
    return store.Ensemble(w.dir).meta()["scope"]


def test_new_opens_a_question_and_the_line_is_not_in_force(w):
    out = w.ok("new", "Game", "--lang", "en", *SCOPE, "--left-out", "Build an original game instead")
    q, = [p for p in w.board() if p.get("kind") == "question"]
    assert q["q"] == "Q-1" and q["agent"] == "conductor" and q["mentions"] == []
    assert q["left_out"] == "Build an original game instead" and q["options"] == ["Agree", "Decline"]
    assert q["text"] == ("The conductor proposes to leave this out: Build an original game instead\n"
                         "Your request: Make a snake game like the classic one\n"
                         "Do you agree to leave it out? Until you agree it is not in force and members follow "
                         "your request as written. If you decline, it is removed from the scope.")
    pending = "(proposed, not in force: waiting for the user to agree on Q-1"
    for text in (out, w.ok("scope"), w.ok("status")):
        assert pending in text
    assert "Awaiting your decision (1)" in w.ok("status")
    assert scope(w)["left_out_state"] == "proposed" and scope(w)["left_out_q"] == "Q-1"
    w.add("dev")
    prompt = w.calls("run")[0]["argv"][-1]
    assert "only the conductor's proposal, and the user has not agreed to it: Build an original game instead" in prompt
    assert "Follow the user's request as written: Make a snake game like the classic one" in prompt


def test_chinese_question_text(w):
    w.ok("new", "游戏", "--lang", "zh", "--request", "做一个贪吃蛇", "--done-when", "能玩", "--left-out", "只做两个模板")
    q, = [p for p in w.board() if p.get("kind") == "question"]
    assert q["text"] == ("指挥提议这次不做：只做两个模板\n你的原话：做一个贪吃蛇\n"
                         "你同意不做这部分吗？你同意之前它不生效，成员按你的原话做；不同意就从范围里去掉。")
    assert q["options"] == ["同意", "不同意"]
    assert "不做的部分：只做两个模板（提议，未生效：等用户在 Q-1 同意；在此之前成员按用户原话做）" in w.ok("status")


def test_nothing_and_user_said_open_no_question(w):
    w.ok("new", "Game", "--lang", "en", *SCOPE, "--left-out", "Nothing.")
    assert not any(p.get("kind") == "question" for p in w.board())
    w.ok("said", "No sound in the game, please", "--kind", "instruction")
    w.ok("scope", *SCOPE, "--left-out", "No sound, the user said so", "--left-out-user-said", "2")
    assert not any(p.get("kind") == "question" for p in w.board())
    assert scope(w)["left_out_state"] == "user_said"
    assert "Left out: No sound, the user said so (stated by the user)" in w.ok("scope")
    assert "ens said #2" in w.ok("scope") and "recorded by the conductor" in w.ok("scope")
    assert w.ens("scope", "--left-out-user-said")[0]


def test_conductor_cannot_answer_but_the_user_can_agree(w):
    w.ok("new", "Game", "--lang", "en", *SCOPE, "--left-out", "Skip art")
    dev = w.add("dev")
    for args, term in ((("answer", "Q-1", "Agree"), "t1"), (("answer", "Q-1", "Agree", "--user"), "t1"),
                       (("answer", "Q-1", "Agree"), dev)):
        code, _, err = w.ens(*args, term=term)
        assert code and "--left-out-user-said" in err
    w.ok("answer", "Q-1", "Agree", "--user", "-e", w.dir.name, term=None)
    assert scope(w)["left_out_state"] == "agreed"
    post = w.board()[-1]
    assert post["kind"] == "scope" and sorted(post["mentions"]) == ["conductor", "dev"]
    assert "The user agreed on Q-1" in post["text"]
    assert "Left out: Skip art (the user agreed on Q-1)" in w.ok("scope")
    assert "No questions awaiting your decision." in w.ok("questions")
    assert "Awaiting your decision (0)" in w.ok("status")
    # 没改过的一行不再问；--confirm 也不改它的状态
    w.ok("scope", *SCOPE, "--left-out", "Skip art")
    w.ok("scope", "--confirm")
    assert [p["q"] for p in w.board() if p.get("kind") == "question"] == ["Q-1"]
    assert scope(w)["left_out_state"] == "agreed"


def test_decline_removes_the_line_and_notifies_everyone(w):
    w.ok("new", "游戏", "--lang", "zh", "--request", "做一个贪吃蛇", "--done-when", "能玩", "--left-out", "不做音效")
    w.add("dev")
    w.ok("answer", "Q-1", "不同意", "--user", "-e", w.dir.name, term=None)
    s = scope(w)
    assert s["left_out"] == "无" and s["left_out_declined"] == "不做音效" and "left_out_state" not in s
    post = w.board()[-1]
    assert post["kind"] == "scope" and sorted(post["mentions"]) == ["conductor", "dev"]
    assert post["text"].startswith("用户在 Q-1 不同意不做「不做音效」，这一条已从范围里去掉。")


def test_confirm_keeps_pending_and_change_withdraws_the_old_question(w):
    w.ok("new", "Game", "--lang", "en", *SCOPE, "--left-out", "Skip art")
    w.ok("scope", "--confirm")
    assert scope(w)["left_out_state"] == "proposed"
    assert [p["q"] for p in w.board() if p.get("kind") == "question"] == ["Q-1"]
    w.ok("scope", *SCOPE, "--left-out", "Skip sound")
    kinds = [(p.get("kind"), p.get("q")) for p in w.board()]
    assert ("withdraw", "Q-1") in kinds and ("question", "Q-2") in kinds
    assert scope(w)["left_out_q"] == "Q-2"
    out = w.ok("questions")
    assert "Q-2" in out and "Q-1" not in out
    assert w.ens("answer", "Q-1", "Agree", "--user", "-e", w.dir.name, term=None)[0]
    # 用户在对话里说过：照用户的话记下，撤回 Q-2
    w.ok("said", "Skip sound please", "--kind", "instruction")
    w.ok("scope", *SCOPE, "--left-out", "Skip sound", "--left-out-user-said", "2")
    assert ("withdraw", "Q-2") in [(p.get("kind"), p.get("q")) for p in w.board()]
    assert "Q-2" not in w.ok("questions")


def test_free_answer_keeps_the_line_proposed(w):
    w.ok("new", "Game", "--lang", "en", *SCOPE, "--left-out", "Skip art")
    w.ok("answer", "Q-1", "Only skip the title screen art", "--user", "-e", w.dir.name, term=None)
    assert scope(w)["left_out_state"] == "proposed"
    assert w.board()[-1]["kind"] == "left_out_open"


def test_old_ensembles_keep_their_line_in_force(w):
    w.ok("new", "Game", "--lang", "en", *SCOPE, "--left-out", "nothing")
    e = store.Ensemble(w.dir)
    meta = e.meta()
    meta["scope"]["left_out"] = "Skip art"
    e.save_meta(meta)
    assert not ops.left_out_pending(meta["scope"])
    w.ok("scope", "--confirm")
    w.ok("scope", *SCOPE, "--left-out", "Skip art")
    assert not any(p.get("kind") == "question" for p in w.board())
    assert "proposed" not in w.ok("status")


def test_reopen_asks_only_about_a_changed_line(w):
    w.ok("new", "Game", "--lang", "en", *SCOPE, "--left-out", "Skip art")
    w.ok("answer", "Q-1", "Agree", "--user", "-e", w.dir.name, term=None)
    w.ok("end")
    w.ok("new", "Game", "--lang", "en", *SCOPE, "--left-out", "Skip art")
    assert [p["q"] for p in w.board() if p.get("kind") == "question"] == ["Q-1"]
    assert scope(w)["left_out_state"] == "agreed"
    w.ok("end")
    w.ok("new", "Game", "--lang", "en", *SCOPE, "--left-out", "Skip art and sound")
    assert [p["q"] for p in w.board() if p.get("kind") == "question"] == ["Q-1", "Q-2"]
    assert scope(w)["left_out_state"] == "proposed" and "Q-2" in w.ok("status")


def test_user_said_needs_matching_evidence(w):
    w.ok("new", "Game", "--lang", "en", *SCOPE, "--left-out", "Nothing")
    w.ok("said", "Make it faster, nothing else", "--kind", "preference")  # #2
    for bad in ("", "x", "0"):  # not numbers: refused before anything is written
        code, _, err = w.ens("scope", *SCOPE, "--left-out", "Skip sound", "--left-out-user-said", bad)
        assert code and "ens said" in err, (bad, err)
    assert not any(p.get("kind") == "question" for p in w.board())
    for missing, why in (("9", "no ens said entry #9"), ("1", "recorded"), ("2,9", "no ens said entry #9")):
        out = w.ok("scope", *SCOPE, "--left-out", f"Skip sound {missing}", "--left-out-user-said", missing)
        assert "Not recorded as the user's words" in out and scope(w)["left_out_state"] == "proposed", (missing, out)
    # the entry exists but does not state the exclusion: the line becomes a proposal and the user is asked
    code, out, _ = w.ens("scope", *SCOPE, "--left-out", "Skip sound and art", "--left-out-user-said", "2")
    assert code == 0 and "Not recorded as the user's words" in out and "Q-4" in out
    assert scope(w)["left_out_state"] == "proposed"
    q = [p for p in w.board() if p.get("kind") == "question"][-1]
    assert "could not match" in q["text"]
    # a retired entry does not count
    w.ok("said", "Skip sound and art", "--kind", "instruction")  # #3
    w.ok("said", "--retire", "3", "wrong")
    out = w.ok("scope", *SCOPE, "--left-out", "Skip sound and art both", "--left-out-user-said", "3")
    assert "retired" in out


def test_user_said_shows_who_recorded_the_evidence(w):
    w.ok("new", "Game", "--lang", "en", *SCOPE, "--left-out", "Nothing")
    w.ok("said", "Skip the sound and the art", "--kind", "instruction")
    out = w.ok("scope", *SCOPE, "--left-out", "Skip sound and art", "--left-out-user-said", "2")
    assert "stated by the user" in out and "ens said #2" in out and "“Skip the sound and the art”" in out
    assert "recorded by the conductor" in out
    post = w.board()[-1]
    assert post["kind"] == "scope" and "ens said #2" in post["text"]
    assert scope(w)["left_out_said"][0]["by"] == "conductor"


def test_said_user_flag_is_refused_from_a_member_terminal(w):
    w.ok("new", "Game", "--lang", "en", *SCOPE, "--left-out", "Nothing")
    code, _, err = w.ens("said", "Skip sound", "--user")
    assert code and "outside" in err
