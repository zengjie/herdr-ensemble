"""Export the board melody without copying task or member details."""
import fcntl
import json
import shlex
import time
import shutil
import subprocess
import sys
import unicodedata
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from . import modinstall, ops, play, quips
from .hc import Hc, HcError
from .messages import agent_msg, msg
from .store import CONDUCTOR, Ensemble, EnsembleError


def fit_title(text):
    # Leave enough room for full-width characters in the video.
    width = 0
    for i, char in enumerate(text):
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
        if width > 38:
            return text[:i] + "…"
    return text


# Dark theme sampled from herdr-mod/preview-closeup.png: chrome, border,
# done at 50%, accent, working, ansi3 and dim, following main.js noteColor.
_COLORS = {"accepted": "#435d8a", "reported": "#96b2d7", "claimed": "#d8be87",
           "returned": "#e5c07b", "open": "#696a6d"}
_LANES = (122, 652, 166, 696, 210, 740)
_FPS = 60


def comments(frames, lines):
    result = []
    for n, (i, line) in enumerate(lines):
        start = frames[i]["start"]
        # Leave the bottom slot free for the finale on short pieces.
        fixed = line == "完结撒花！" or (line == "前方高能" and frames[-1]["start"] - start >= 2)
        result.append(dict(text=line, start=start, top=_LANES[n % len(_LANES)], fixed=fixed, tint=n % 7))
    return result


def render(staff, title, subtitle, page=0, beat=0, scrolling=False):
    rows = max(2, (len(staff) + 15) // 16)
    height = (844 if scrolling else 608) + (rows - 2) * 200
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="{height}">',
           f'<rect width="1080" height="{height}" fill="#101114"/>',
           f'<text x="64" y="60" font-size="42" font-weight="bold" fill="#eeeeef">{escape(fit_title(title))}</text>',
           f'<text x="66" y="{105 if title else 80}" font-size="26" fill="#98999b">{escape(subtitle)}</text>']
    # Use the actual board glyph, including its viewBox, in both editable and wheel installs.
    clef = (modinstall._source() / "assets/mark-clef.svg").read_text(encoding="utf-8")
    clef = clef.replace('width="24" height="24"', 'width="140" height="140"').replace("currentColor", "#98999b")
    frames = []
    for i, ((pos, state, _), (_, beats, _, first)) in enumerate(zip(staff, play.score(staff))):
        row, col = divmod(i, 16)
        base = (400 if scrolling else 316) + row * 200 + (92 if len(staff) <= 16 else 0)
        if not col:
            for j in range(5):
                svg.append(f'<path d="M64 {base-j*20}h952" stroke="#2c2e31" stroke-width="2"/>')
            svg.append(f'<g transform="translate(30 {base-110})">{clef}</g>')
        x, y = 160 + col * 52 + (col // 4) * 16, base - pos * 10
        color = _COLORS[state]
        if state == "returned":
            svg.append(f'<text x="{x-32}" y="{y+11}" font-size="34" fill="{color}">♯</text>')
        if beats != 4:
            top = base - 134 if beats == 0.5 else y - 64
            svg.append(f'<path d="M{x+10} {y}V{top}" stroke="{color}" stroke-width="4"/>')
            if beats == 0.5 and first:
                n = sum(s == "accepted" for _, s, _ in staff[i:i+4])
                svg.append(f'<path d="M{x+8} {top}h{max(18,52*(n-1)+4)}" stroke="{color}" stroke-width="10"/>')
        fill = color if beats <= 1 else "#101114"
        svg.append(f'<ellipse cx="{x}" cy="{y}" rx="11" ry="7" transform="rotate(-22 {x} {y})" '
                   f'fill="{fill}" stroke="{color}" stroke-width="5"/>')
        frames.append(dict(x=x, y=y, page=page, start=beat * 60 / play.TEMPO))
        beat += beats
    return "".join(svg) + "</svg>", frames, beat


def movie(folder, staff, title, subtitle, instrument, lines):
    frames = []
    beat = 0
    for page, offset in enumerate(range(0, len(staff), 32)):
        svg, part, beat = render(staff[offset:offset+32], title, subtitle, page, beat, bool(lines))
        (folder / f"{page}.svg").write_text(svg)
        frames.extend(part)
    (folder / "comments.json").write_text(json.dumps(comments(frames, lines)))
    (folder / "frames.json").write_text(json.dumps(frames))
    subprocess.run(["swift", "-suppress-warnings", str(Path(__file__).with_suffix(".swift")),
                    str(_FPS), str(quips.SPEED), str(quips.MAX_WIDTH), str(play.INSTRUMENTS[instrument])],
                   cwd=folder, check=True, capture_output=True, timeout=180)


_WAIT = 120


def _online(e):
    member = e.members().get(CONDUCTOR, {})
    if e.meta().get("ended") or member.get("dismissed") or not member.get("terminal"):
        return False
    try:
        return (Hc().get(member["terminal"]) or {}).get("state") == "live"
    except (HcError, OSError):
        return False


def _ask(e, path, instrument, no_title, no_danmaku, reveal, counts):
    """Have the conductor write only to a private staging folder, never a caller-supplied path."""
    if not _online(e):
        return None, msg("share_unavailable")
    with (e.path / "share.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise EnsembleError(msg("share_pending")) from None
        with TemporaryDirectory(dir=e.path, prefix="share-") as temp:
            target = Path(temp).absolute() / ("export" + path.suffix)
            # A private receipt travels with the staged video, never with the public export.
            receipt = target.parent / "caption-counts.json"
            receipt.write_text("null")
            args = ["ens", "share", "-e", e.id, "-o", str(target), "--instrument", instrument]
            if no_title:
                args.append("--no-title")
            if no_danmaku:
                args.append("--no-danmaku")
            text = agent_msg("share_request", counts[0], "yes" if counts[1] else "no",
                             shlex.join(args), " and reveal it in Finder" if reveal else "")
            with e.lock():
                if e.meta().get("ended"):
                    return None, msg("share_unavailable")
                ops._append(e, e.members(), "user", text, kind="share_request", notify=[CONDUCTOR])
            deadline = time.monotonic() + _WAIT
            check_live = time.monotonic() + 5
            while time.monotonic() < deadline:
                if target.is_file() or target.with_suffix(".mid").is_file():
                    # The exporting process holds this same lock until both files are complete.
                    with e.lock():
                        if target.suffix.lower() == ".mp4" and target.is_file():
                            counts = json.loads(receipt.read_text())
                            summary = msg("share_template_count", *counts) if counts else None
                            return [(path, target.read_bytes())], summary
                        if target.with_suffix(".mid").is_file():
                            return [(path.with_suffix(ext), target.with_suffix(ext).read_bytes())
                                    for ext in (".svg", ".mid")], None
                if time.monotonic() >= check_live:
                    if not _online(e):
                        return None, msg("share_unavailable")
                    check_live = time.monotonic() + 5
                time.sleep(0.5)
            return None, msg("share_timeout")


def _render(e, path, instrument, no_title, no_danmaku):
    data = e.tasks()
    staff = play.staff(e, data)
    if not staff:
        raise EnsembleError(msg("play_empty"))
    title, lines = quips.captions(e, data, staff, no_title, no_danmaku)
    count = msg("share_one_note") if len(staff) == 1 else msg("share_notes", len(staff))
    subtitle = f'{e.id}   /   {msg("share_" + instrument)}   /   {count}'
    midi = play.midi(play.score(staff), instrument)
    error = None
    if path.suffix.lower() == ".mp4":
        error = msg("share_requires")
        if sys.platform == "darwin" and shutil.which("swift"):
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)
                (folder / "score.mid").write_bytes(midi)
                try:
                    movie(folder, staff, title, subtitle, instrument, lines)
                except (OSError, subprocess.SubprocessError) as exc:
                    error = msg("share_renderer", exc)
                else:
                    # Count what actually appeared, after spacing, duplicate suppression and the finale.
                    supplied = {task["id"]: task.get("quip") for task in data["tasks"]}
                    built_in = sum(line != supplied[staff[i][2]] for i, line in lines)
                    return [(path, (folder / "share.mp4").read_bytes())], None, (len(lines), built_in)
        path = path.with_suffix(".svg")
    svg, _, _ = render(staff, title, subtitle)
    warning = msg("share_fallback", error) if error else None
    return [(path, svg.encode()), (path.with_suffix(".mid"), midi)], warning, None


def run(e: Ensemble, output: str | None, instrument: str | None, no_title: bool, no_danmaku: bool,
        *, terminal=None, ask=False, reveal=False) -> int:
    path = Path(output or f"{e.id}.mp4").expanduser().absolute()
    if not path.name:
        raise EnsembleError(msg("share_format"))
    if not path.suffix:
        path = path.with_suffix(".mp4")
    if path.suffix.lower() not in (".mp4", ".svg"):
        raise EnsembleError(msg("share_format"))
    if path.exists():
        raise EnsembleError(msg("share_exists", path))
    instrument = instrument or play.chosen_instrument()
    data = e.tasks()
    if not play.staff(e, data):
        raise EnsembleError(msg("play_empty"))
    missing = set(quips.missing(e, data))
    counts = (0 if no_danmaku or path.suffix.lower() == ".svg" else len(missing - {"title"}),
              int(not no_title and "title" in missing))
    files = notice = None
    try:
        who = ops.who_is(e, terminal)
        if any(counts) and who != CONDUCTOR:
            if ask:
                files, notice = _ask(e, path, instrument, no_title, no_danmaku, reveal, counts)
            elif who is None:
                notice = msg("share_tip", *counts)
        if files is None:
            files, warning, rendered = _render(e, path, instrument, no_title, no_danmaku)
            if warning:
                print(warning, file=sys.stderr)
            if rendered and ask:
                notice = " ".join(filter(None, (notice, msg("share_template_count", *rendered))))
            if rendered and path.parent.parent == e.path.absolute() and path.parent.name.startswith("share-"):
                receipt = path.parent / "caption-counts.json"
                if receipt.is_file():
                    receipt.write_text(json.dumps(rendered))
        with e.lock():
            for dest, _ in files:
                if dest.exists():
                    raise EnsembleError(msg("share_exists", dest))
            for dest, content in files:
                with dest.open("xb") as target:
                    target.write(content)
                print(dest)
        if notice:
            print(notice, file=sys.stderr)
        if reveal:
            subprocess.run(["open", "-R", *(str(dest) for dest, _ in files)], check=True)
        return 0
    except (OSError, subprocess.CalledProcessError) as exc:
        raise EnsembleError(msg("share_failed", exc)) from exc
