"""Attachments on posts, the nudge for long posts, and the survey numbers for the post-length trial."""
import json

import pytest

from ensemble import notes


@pytest.fixture
def no_temp(monkeypatch):
    # The test's own files live in the system temporary directory; without this every path would be allowed.
    monkeypatch.setattr(notes, "temp_dirs", lambda: [])


def usage_rows(w):
    return [json.loads(line) for line in (w.dir / "usage.jsonl").read_text().splitlines()]


def test_attach_copies_the_file_into_notes_and_names_it_in_the_post(w, no_temp):
    w.start()
    term = w.add("dev", workspace="inherit")
    log = w.workdir / "pytest.log"
    log.write_text("812 passed\n")
    out = w.ok("post", "--task", "E-1", "--attach", str(log), "@conductor [checkpoint] tests pass", term=term)
    post = w.board()[-1]
    stored = w.dir / "notes" / f"E-1-dev-{post['seq']}.log"
    assert stored.read_text() == "812 passed\n"
    assert post["attachments"] == [{"path": str(stored), "name": "pytest.log", "size": 11}]
    assert post["text"].endswith(f"附件：{stored}（11 B）")
    assert f"附件：{stored}（11 B）" in out
    # ens show prints the path; --attach prints the text
    shown = w.ok("show", str(post["seq"]))
    assert str(stored) in shown and "812 passed" not in shown.replace(post["text"], "")
    shown = w.ok("show", str(post["seq"]), "--attach")
    assert f"== #{post['seq']} 的附件 {stored}" in shown and "812 passed" in shown
    # also through the task
    assert "812 passed" in w.ok("show", "E-1", "--attach")


def test_two_attachments_get_numbered_names_and_a_post_without_task_uses_post(w, no_temp):
    w.start()
    a, b = w.workdir / "a.md", w.workdir / "b.txt"
    a.write_text("A")
    b.write_text("B")
    w.ok("post", "--attach", str(a), "--attach", str(b), "two files")
    seq = w.board()[-1]["seq"]
    names = sorted(p.name for p in (w.dir / "notes").iterdir())
    assert names == [f"post-conductor-{seq}-2.txt", f"post-conductor-{seq}.md"]


def test_attach_refuses_big_missing_and_outside_files_and_posts_nothing(w, no_temp, tmp_path, monkeypatch):
    w.start()
    before = len(w.board())
    monkeypatch.setattr(notes, "MAX_BYTES", 2048)
    big = w.workdir / "big.bin"
    big.write_bytes(b"x" * 2049)
    code, _, err = w.ens("post", "--attach", str(big), "x")
    assert code == 1 and "超过单个附件上限 2.0 KB" in err and "缩小文件" in err
    monkeypatch.setattr(notes, "MAX_BYTES", 40 * 1024 * 1024)
    code, _, err = w.ens("post", "--attach", str(w.workdir / "nope.md"), "x")
    assert code == 1 and "不存在" in err
    outside = tmp_path / "elsewhere.md"
    outside.write_text("secret")
    code, _, err = w.ens("post", "--attach", str(outside), "x")
    assert code == 1 and "不在可以附上的位置" in err and str(w.workdir.resolve()) in err
    assert len(w.board()) == before
    assert not (w.dir / "notes").exists() or not any((w.dir / "notes").iterdir())


def test_a_member_attaches_only_from_its_own_workspace(w, no_temp):
    w.start()
    term = w.add("dev", workspace="inherit")
    inside = w.workdir / "ok.md"
    inside.write_text("ok")
    w.ok("post", "--attach", str(inside), "@conductor note", term=term)
    # The state directory is allowed too
    own = w.dir / "scratch.md"
    own.write_text("from state")
    w.ok("post", "--attach", str(own), "@conductor note 2", term=term)
    assert len([p for p in w.board() if p.get("attachments")]) == 2


def test_a_failed_post_removes_the_copied_files(w, no_temp):
    w.start()
    f = w.workdir / "a.md"
    f.write_text("A")
    code, _, err = w.ens("post", "--attach", str(f), "@nobody hello")
    assert code == 1
    assert not (w.dir / "notes").exists() or not any((w.dir / "notes").iterdir())


def test_return_can_attach(w, no_temp):
    w.start()
    term = w.add("dev", workspace="inherit")
    w.ok("read", term=term)
    w.ok("post", "--task", "E-1", "@conductor [done] done", term=term)
    diff = w.workdir / "review.diff"
    diff.write_text("- old\n+ new\n")
    out = w.ok("return", "E-1", "--attach", str(diff), "see the diff")
    post = w.board()[-1]
    assert post["kind"] == "return" and post["attachments"][0]["name"] == "review.diff"
    assert "附件：" in out and w.tasks()["E-1"]["state"] == "returned"


def test_show_attach_caps_the_output_and_skips_binary_files(w, no_temp, monkeypatch):
    monkeypatch.setattr(notes, "SHOW_CHARS", 10)
    w.start()
    text, binary = w.workdir / "long.txt", w.workdir / "image.png"
    text.write_text("0123456789abcdef")
    binary.write_bytes(b"\x89PNG\0\0")
    w.ok("post", "--attach", str(text), "--attach", str(binary), "files")
    seq = w.board()[-1]["seq"]
    out = w.ok("show", str(seq), "--attach")
    assert "0123456789" in out and "abcdef" not in out
    assert "Printed 10 of 16 characters. Read the rest from the file:" in out
    assert "这是二进制文件，不打印" in out


def test_long_delivery_post_is_published_with_the_order_nudge(w, monkeypatch):
    w.start()
    term = w.add("dev")
    w.ok("read", term=term)
    out = w.ok("post", "--task", "E-1", "@conductor [checkpoint] " + "x" * 1200, term=term)
    assert "This delivery post is 1224 characters, over the 1200" in out
    assert "can it be merged; commit IDs; checks and results; what was not done or needs attention" in out
    assert "`ens post --attach <file>`" in out
    assert w.board()[-1]["text"].endswith("x" * 10)
    short = w.ok("post", "--task", "E-1", "@conductor [checkpoint] ok", term=term)
    assert "characters" not in short
    # ordinary posts: 800
    out = w.ok("post", "y" * 801)
    assert "This post is 801 characters, over 800. It was posted." in out
    assert "characters" not in w.ok("post", "y" * 800)
    monkeypatch.setenv("ENSEMBLE_POST_LIMIT", "100")
    assert "over 100" in w.ok("post", "y" * 101)
    monkeypatch.setenv("ENSEMBLE_DELIVERY_POST_LIMIT", "0")
    assert "characters" not in w.ok("post", "--task", "E-1", "@conductor [checkpoint] " + "x" * 5000, term=term)


def test_usage_records_posts_and_attachment_reads_and_survey_reports_them(w, no_temp):
    w.start()
    term = w.add("dev", workspace="inherit")
    w.ok("read", term=term)
    log = w.workdir / "log.txt"
    log.write_text("evidence")
    w.ok("post", "--task", "E-1", "--attach", str(log), "@conductor [checkpoint] " + "x" * 1300, term=term)
    first = w.board()[-1]["seq"]
    w.ok("post", "--task", "E-1", "--attach", str(log), "@conductor [done] short", term=term)
    second = w.board()[-1]["seq"]
    w.ok("show", str(first), "--attach")          # the conductor reads one of the two
    w.ok("show", str(second), "--attach", term=term)  # the author reading its own does not count
    w.ok("show", str(second))                      # without --attach nothing is read
    rows = usage_rows(w)
    posts = [r["post"] for r in rows if r["command"] == "post" and "post" in r]
    assert posts[0] == {"seq": first, "kind": "checkpoint", "length": 1324, "attachments": 1, "nudged": True}
    assert posts[1] == {"seq": second, "kind": "done", "length": 23, "attachments": 1, "nudged": False}
    shows = [r for r in rows if r["command"] == "show"]
    assert [r.get("attach_read") for r in shows] == [[first], [second], None]
    report = json.loads(w.ok("survey", "-e", w.dir.name, "--json"))
    row = report["posts"][0]
    assert row["delivery_posts"] == 2 and row["median"] == 23 and row["p90"] == 1324
    assert row["over_share"] == 50 and row["nudged"] == 1
    assert row["attachments"] == 2 and row["attachments_read"] == 1
    out = w.ok("survey", "-e", w.dir.name)
    assert "帖子长度和附件" in out
    assert "交付帖 2 条，长度中位 23、90% 在 1324 以内，超过 1200 的占 50%，提醒了 1 次；附件写了 2 个，其中 1 个被别人用 ens show --attach 读过（50%）" in out


def test_all_attachments_of_one_ensemble_are_capped_in_total(w, no_temp, monkeypatch):
    w.start()
    monkeypatch.setattr(notes, "MAX_TOTAL_BYTES", 3000)
    first = w.workdir / "first.bin"
    first.write_bytes(b"x" * 2000)
    w.ok("post", "--attach", str(first), "@conductor first")
    before = len(w.board())
    second = w.workdir / "second.bin"
    second.write_bytes(b"x" * 1500)
    code, _, err = w.ens("post", "--attach", str(second), "x")
    assert code == 1 and "notes/" in err and "不会自动删除" in err
    assert len(w.board()) == before
    assert len(list((w.dir / "notes").iterdir())) == 1


def test_show_reads_a_big_zip_only_as_a_path_and_prints_no_text_of_a_big_file(w, no_temp, monkeypatch):
    w.start()
    zipped = w.workdir / "evidence.zip"
    zipped.write_bytes(b"PK\x03\x04\x14\x00" + b"\x00" * 4000 + b"x" * 200000)
    w.ok("post", "--attach", str(zipped), "bundle")
    seq = w.board()[-1]["seq"]
    out = w.ok("show", str(seq), "--attach")
    assert "二进制文件" in out and "PK" not in out
    text = w.workdir / "log.txt"
    text.write_text("Q" * 50000)
    w.ok("post", "--attach", str(text), "log")
    seq = w.board()[-1]["seq"]
    out = w.ok("show", str(seq), "--attach")
    assert out.count("Q") == 12000


def test_agy_scratch_folder_of_a_conversation_is_allowed_but_the_rest_of_gemini_is_not(w, no_temp, tmp_path, monkeypatch):
    base = tmp_path / "brain"
    monkeypatch.setattr(notes, "agent_scratch_base", lambda: base)
    w.start()
    shot = base / "0a1c05d7" / "scratch" / "deep" / "shot.png"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(b"png")
    code, out, _ = w.ens("post", "--attach", str(shot), "@conductor shot")
    assert code == 0 and (w.dir / "notes").is_dir()
    assert len(list((w.dir / "notes").iterdir())) == 1
    # Other files of the conversation folder and of the agent's home stay refused, and the refusal says why
    for bad in (base / "0a1c05d7" / "overview.txt", base / "0a1c05d7" / "scratch.png", tmp_path / "oauth_creds.json"):
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text("private")
        code, _, err = w.ens("post", "--attach", str(bad), "x")
        assert code == 1 and "不在可以附上的位置" in err and "私人" in err and "scratch" in err
    assert len(list((w.dir / "notes").iterdir())) == 1
