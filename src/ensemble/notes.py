"""Attachments for board posts, and the nudge for long posts.

`ens post --attach <file>` and `ens return --attach <file>` copy the file into
<state dir>/notes/<task or post>-<author>-<post number><extension>, so evidence survives the
member's temporary directory. The post records the copies in its `attachments` field and gets
one line per copy naming the stored path and the size.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from .messages import agent_msg, msg
from .store import CONDUCTOR, Ensemble, EnsembleError

FOLDER = "notes"
# One attachment may be this big: the evidence bundles of a game ensemble reached 38 MB.
MAX_BYTES = 40 * 1024 * 1024
# All attachments of one ensemble together, so they cannot fill the disk. Nothing removes them.
MAX_TOTAL_BYTES = 500 * 1024 * 1024
# Bytes read from the start of a file to tell whether it is binary.
HEAD_BYTES = 4096
# Characters of attachment text `ens show --attach` prints in one call.
SHOW_CHARS = 12000

# A delivery post ([done], [checkpoint]) longer than this gets the nudge; other posts use POST_LIMIT.
DELIVERY_LIMIT = 1200
POST_LIMIT = 800
DELIVERY_TAGS = ("done", "checkpoint")


def limits() -> tuple[int, int]:
    """(delivery limit, ordinary post limit) in characters.

    SETTINGS STORE: once the settings store is merged, read the two limits
    from it here (keys post_limit.delivery and post_limit.ordinary), keeping the environment
    variables as overrides. Until then: environment variable, else the constant.
    """
    def read(name: str, default: int) -> int:
        try:
            return max(0, int(os.environ.get(name, default)))
        except ValueError:
            return default
    return read("ENSEMBLE_DELIVERY_POST_LIMIT", DELIVERY_LIMIT), read("ENSEMBLE_POST_LIMIT", POST_LIMIT)


def kind_of(text: str) -> str:
    """The kind recorded in usage: the leading tag such as done, checkpoint, blocked, or post."""
    from .ops import leading_tag

    return leading_tag(text) or "post"


def nudge(text: str) -> list[str]:
    """Lines to print after a post that is longer than its limit. Empty when within the limit."""
    delivery, ordinary = limits()
    length = len(text)
    if kind_of(text) in DELIVERY_TAGS:
        if delivery and length > delivery:
            return [agent_msg("post_long_delivery", length, delivery), agent_msg("post_order")]
        return []
    if ordinary and length > ordinary:
        return [agent_msg("post_long", length, ordinary)]
    return []


def temp_dirs() -> list[str]:
    """System temporary directories (tests replace this, because their own files live there)."""
    return [tempfile.gettempdir(), os.environ.get("TMPDIR"), "/tmp", "/var/folders"]  # realpath turns /tmp into its real folder


def _roots(e: Ensemble, who: str) -> list[Path]:
    """Folders an attachment may come from: the caller's workspace (the ensemble folder for the
    conductor), the ensemble state directory and the system temporary directories."""
    members, meta = e.members(), e.meta()
    workspace = meta.get("cwd") if who == CONDUCTOR else (members.get(who) or {}).get("workspace")
    places = [workspace, str(e.path), *temp_dirs()]
    roots = []
    for place in places:
        if place:
            real = Path(os.path.realpath(place))
            if real not in roots:
                roots.append(real)
    return roots


def check(e: Ensemble, who: str, files: list[str] | None) -> list[Path]:
    """Resolve and check the files to attach before anything is posted. Refuses a file over
    MAX_BYTES, and a set of files that would take the notes folder past MAX_TOTAL_BYTES."""
    sources = []
    for raw in files or []:
        path = Path(os.path.realpath(os.path.expanduser(raw)))
        if not path.is_file():
            raise EnsembleError(msg("attach_missing", raw))
        size = path.stat().st_size
        if size > MAX_BYTES:
            raise EnsembleError(msg("attach_too_big", raw, size_text(size), size_text(MAX_BYTES)))
        roots = _roots(e, who)
        if not any(path.is_relative_to(root) for root in roots):
            raise EnsembleError(msg("attach_outside", raw, msg("separator").join(str(r) for r in roots)))
        sources.append(path)
    if sources:
        held = _held(e)
        incoming = sum(path.stat().st_size for path in sources)
        if held + incoming > MAX_TOTAL_BYTES:
            raise EnsembleError(msg("attach_total_too_big", size_text(held), size_text(incoming),
                                    size_text(MAX_TOTAL_BYTES)))
    return sources


def _held(e: Ensemble) -> int:
    """Bytes already stored in this ensemble's notes folder (files directly inside it)."""
    folder = e.path / FOLDER
    if not folder.is_dir():
        return 0
    return sum(item.stat().st_size for item in folder.iterdir() if item.is_file())


def store(e: Ensemble, sources: list[Path], seq: int, task: str | None, who: str) -> list[dict]:
    """Copy the files into the notes folder. Returns the attachments field of the post."""
    if not sources:
        return []
    folder = e.path / FOLDER
    folder.mkdir(exist_ok=True)
    stored = []
    for i, source in enumerate(sources):
        name = f"{task or 'post'}-{who}-{seq}" + (f"-{i + 1}" if i else "") + source.suffix
        target = folder / name
        shutil.copyfile(source, target)
        stored.append({"path": str(target), "name": source.name, "size": target.stat().st_size})
    return stored


def remove(stored: list[dict]) -> None:
    for item in stored:
        try:
            os.unlink(item["path"])
        except OSError:
            pass


def lines(stored: list[dict]) -> str:
    return "\n".join(msg("attached_line", item["path"], size_text(item["size"])) for item in stored)


def size_text(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024 / 1024:.1f} MB"


def show(posts: list[dict], budget: int | None = None) -> list[int]:
    """Print the text of the posts' attachments, at most `budget` characters in all.
    Returns the post numbers whose attachments were printed, for the usage journal."""
    budget = SHOW_CHARS if budget is None else budget
    read = []
    for p in posts:
        for item in p.get("attachments") or []:
            path = Path(item["path"])
            print(msg("attach_show_head", p["seq"], path, size_text(item.get("size", 0))))
            try:
                with open(path, "rb") as f:
                    head = f.read(HEAD_BYTES)
                    if b"\0" in head:
                        print(msg("attach_show_binary", path))
                        print()
                        continue
                    data = head + f.read()
            except OSError:
                print(msg("attach_show_missing", path))
                print()
                continue
            text = data.decode("utf-8", errors="replace")
            if p["seq"] not in read:
                read.append(p["seq"])
            if budget <= 0:
                print(agent_msg("attach_show_more", 0, len(text), path))
            elif len(text) > budget:
                print(text[:budget])
                print(agent_msg("attach_show_more", budget, len(text), path))
                budget = 0
            else:
                print(text)
                budget -= len(text)
            print()
    return read
