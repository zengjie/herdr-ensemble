"""ens show N of a post that mentions the caller counts that mention as read (#1031)."""
from ensemble import ops, store, wait


def test_show_marks_only_that_mention_as_read(w):
    w.start()
    term = w.add("dev")
    w.ok("read", term=term)
    w.ok("post", "--task", "E-1", "@dev first")
    first = w.board()[-1]["seq"]
    w.ok("post", "--task", "E-1", "@dev second")
    second = w.board()[-1]["seq"]
    w.ok("post", "no mention")
    plain = w.board()[-1]["seq"]
    before = w.members()["dev"]["last_read_seq"]

    w.ok("show", str(first), term=term)
    m = w.members()["dev"]
    assert m["read_mentions"] == [first] and m["last_read_seq"] == before
    # a post that does not mention the caller changes nothing
    w.ok("show", str(plain), term=term)
    assert w.members()["dev"]["read_mentions"] == [first]

    e = store.Ensemble(w.dir)
    assert f"1 条未读点名：#{second}，" in ops.unread_hint(e, "dev", e.members()["dev"])
    assert f"#{first}" not in ops.unread_hint(e, "dev", e.members()["dev"])
    # ens wait no longer counts it
    assert [p["seq"] for p in wait.pending(e, "dev")] == [second]
    # the done refusal lists only the other unread mention (and, as before, prints it, which reads it)
    code, _, err = w.ens("post", "--task", "E-1", "@conductor [done] ok", term=term)
    assert code == 1 and f"#{second}" in err and f"#{first}: " not in err
    assert "read_mentions" not in w.members()["dev"]


def test_ens_read_still_shows_a_shown_post_and_clears_the_record(w):
    w.start()
    term = w.add("dev")
    w.ok("read", term=term)
    w.ok("post", "--task", "E-1", "@dev first")
    first = w.board()[-1]["seq"]
    w.ok("post", "--task", "E-1", "@dev second")
    w.ok("show", str(first), term=term)
    out = w.ok("read", term=term)
    assert "first" in out and "second" in out
    assert "read_mentions" not in w.members()["dev"]


def test_shown_mention_is_not_resent_and_not_in_the_watch(w):
    w.start()
    term = w.add("dev")
    w.ok("read", term=term)
    w.ok("post", "--task", "E-1", "@dev look")
    seq = w.board()[-1]["seq"]
    w.ok("show", str(seq), term=term)
    m = w.members()["dev"]
    m["pending_send"] = {"terminal": m["terminal"], "seq": seq}
    from ensemble import delivery

    assert delivery.pending_send(m) is None
    unread = [p for p in store.Ensemble(w.dir).posts(m["last_read_seq"])
              if "dev" in p["mentions"] and p["seq"] not in ops.shown_mentions(m)]
    assert unread == []
