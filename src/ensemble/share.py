"""Export the board melody without copying task or member details."""
import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import unicodedata
import wave
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from . import modinstall, ops, play, quips, soundtrack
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


def render(staff, title, subtitle, page=0, beat=0, scrolling=False, covered=False):
    rows = max(2, (len(staff) + 15) // 16)
    height = (844 if scrolling else 608) + (rows - 2) * 200
    ink = "#dce4f1" if covered else "#98999b"
    rule = "#748097" if covered else "#2c2e31"
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="{height}">',
           '' if covered else f'<rect width="1080" height="{height}" fill="#101114"/>',
           f'<text x="64" y="60" font-size="42" font-weight="bold" fill="#eeeeef">{escape(fit_title(title))}</text>',
           f'<text x="66" y="{105 if title else 80}" font-size="26" fill="{ink}">{escape(subtitle)}</text>']
    # Use the actual board glyph, including its viewBox, in both editable and wheel installs.
    clef = (modinstall._source() / "assets/mark-clef.svg").read_text(encoding="utf-8")
    clef = clef.replace('width="24" height="24"', 'width="140" height="140"').replace("currentColor", "#98999b")
    frames = []
    notes = play.score(staff)
    for i, ((pos, state, *_), (_, beats, _, first, rest)) in enumerate(zip(staff, notes)):
        beat += rest
        row, col = divmod(i, 16)
        base = (400 if scrolling else 316) + row * 200 + (92 if len(staff) <= 16 else 0)
        if covered:
            base = 518
        if not col:
            for j in range(5):
                svg.append(f'<path d="M64 {base-j*20}h952" stroke="{rule}" stroke-width="2"/>')
            svg.append(f'<g transform="translate(30 {base-110})">{clef}</g>')
        x, y = 160 + col * 52 + (col // 4) * 16, base - pos * 10
        color = "#eef4ff" if covered and state in ("accepted", "open") else _COLORS[state]
        if state == "returned":
            svg.append(f'<text x="{x-32}" y="{y+11}" font-size="34" fill="{color}">♯</text>')
        if beats != 4:
            top = base - 134 if beats == 0.5 else y - 64
            svg.append(f'<path d="M{x+10} {y}V{top}" stroke="{color}" stroke-width="4"/>')
            if beats == 0.5 and first:
                n = 1  # 横梁连起这一组里接着的八分音符，最多四个
                while (n < 4 and i + n < len(notes) and staff[i + n].state == "accepted"
                       and notes[i + n].beats == 0.5 and not notes[i + n].first):
                    n += 1
                svg.append(f'<path d="M{x+8} {top}h{max(18,52*(n-1)+4)}" stroke="{color}" stroke-width="10"/>')
        fill = color if beats <= 1 else "#101114"
        svg.append(f'<ellipse cx="{x}" cy="{y}" rx="11" ry="7" transform="rotate(-22 {x} {y})" '
                   f'fill="{fill}" stroke="{color}" stroke-width="5"/>')
        frames.append(dict(x=x, y=y, page=page, start=beat * 60 / play.TEMPO))
        beat += beats
    return "".join(svg) + "</svg>", frames, beat


def swift(folder, instrument, *mode):
    subprocess.run(["swift", "-suppress-warnings", str(Path(__file__).with_suffix(".swift")),
                    "30" if "cover" in mode else str(_FPS), str(quips.SPEED), str(quips.MAX_WIDTH),
                    str(play.INSTRUMENTS[instrument]), *mode],
                   cwd=folder, check=True, capture_output=True, timeout=180)


def movie(folder, staff, title, subtitle, instrument, lines, covered=False):
    frames = []
    beat = 0
    size = 16 if covered else 32
    for page, offset in enumerate(range(0, len(staff), size)):
        svg, part, beat = render(staff[offset:offset+size], title, subtitle, page, beat, bool(lines), covered)
        (folder / f"{page}.svg").write_text(svg)
        frames.extend(part)
    (folder / "comments.json").write_text(json.dumps(comments(frames, lines)))
    (folder / "frames.json").write_text(json.dumps(frames))
    if covered:
        swift(folder, instrument, str(beat * 60 / play.TEMPO), "cover")
    else:
        swift(folder, instrument)


_WAIT = 120


def score_availability():
    try:
        provider = soundtrack.provider()
    except (soundtrack.Unavailable, OSError):
        return json.dumps({"available": False})
    result = {"available": True}
    # A hover estimate must neither submit work nor write provider logs to the board.
    with TemporaryDirectory() as tmp:
        try:
            quote = soundtrack.call(provider, tmp, tmp, "estimate", timeout=10)
            result.update(cost=quote["cost"], currency=quote["currency"], seconds=quote["seconds"])
        except soundtrack.Unavailable:
            pass
    return json.dumps(result)


def _online(e):
    member = e.members().get(CONDUCTOR, {})
    if e.meta().get("ended") or member.get("dismissed") or not member.get("terminal"):
        return False
    try:
        return (Hc().get(member["terminal"]) or {}).get("state") == "live"
    except (HcError, OSError):
        return False


def complete_request(e, request):
    if not re.fullmatch(r"share-[a-z0-9_]+", request):
        raise EnsembleError(msg("quip_request_expired"))
    try:
        (e.path / request / "done").touch()
    except FileNotFoundError:
        raise EnsembleError(msg("quip_request_expired")) from None
    return 0


def _ask(e, counts, need_cover=False):
    if not _online(e):
        return msg("share_unavailable")
    with (e.path / "share.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise EnsembleError(msg("share_pending")) from None
        with TemporaryDirectory(dir=e.path, prefix="share-") as temp:
            ready = Path(temp) / "done"
            command = shlex.join(["ens", "quip", "-e", e.id, "--done", ready.parent.name])
            text = agent_msg("share_request", counts[0], "yes" if counts[1] else "no", command)
            if need_cover:
                text += " " + agent_msg("cover_request")
            with e.lock():
                members = e.members()
                if e.meta().get("ended") or members.get(CONDUCTOR, {}).get("dismissed"):
                    return msg("share_unavailable")
                ops._append(e, members, "user", text, kind="share_request", notify=[CONDUCTOR])
            deadline = time.monotonic() + _WAIT
            check_live = time.monotonic() + 5
            while time.monotonic() < deadline:
                if ready.is_file():
                    return None
                if time.monotonic() >= check_live:
                    if not _online(e):
                        return msg("share_unavailable")
                    check_live = time.monotonic() + 5
                time.sleep(0.5)
            return msg("share_timeout")


def _renderer_error(exc):
    if isinstance(exc, subprocess.CalledProcessError) and exc.returncode < 0:
        if (os.environ.get("CODEX_SANDBOX") == "seatbelt" and exc.returncode == -signal.SIGABRT
                and b"AVAudioUnitSampler init" in (exc.stderr or b"")):
            return msg("share_sandbox")
        try:
            name = signal.Signals(-exc.returncode).name
        except ValueError:
            name = str(-exc.returncode)
        return msg("share_signal", name)
    return msg("share_renderer", exc)


def _scored(e, path, instrument, options, folder, staff, title, subtitle, midi, motif):
    cover, tracks = soundtrack.takes(e, folder, midi, options, lambda: swift(folder, instrument, "wav"), motif)
    length = sum(n.beats + n.rest for n in play.score(staff)) * 60 / play.TEMPO
    videos = []
    for i, track in tracks:
        take = folder / str(i)
        take.mkdir()
        with wave.open(str(track)) as audio:
            duration = audio.getnframes() / audio.getframerate()
        if duration < length:
            raise soundtrack.Unavailable(msg("score_short", i))
        (take / "take.wav").symlink_to(track.absolute())
        shutil.copyfile(cover, take / "cover")
        movie(take, staff, title, subtitle, instrument, [], covered=True)
        videos.append((path.with_stem(f"{path.stem}-{i}"), (take / "share.mp4").read_bytes()))
    return videos


def _render(e, path, instrument, no_title, no_danmaku, scoring=None):
    data = e.tasks()
    staff = play.staff(e, data)
    if not staff:
        raise EnsembleError(msg("play_empty"))
    title, lines = quips.captions(e, data, staff, no_title, no_danmaku)
    count = msg("share_one_note") if len(staff) == 1 else msg("share_notes", len(staff))
    subtitle = f'{e.id}   /   {msg("share_" + instrument)}   /   {count}'
    midi = play.midi(play.score(staff), instrument)
    error = warning = None
    if path.suffix.lower() == ".mp4":
        error = msg("share_requires")
        if sys.platform == "darwin" and shutil.which("swift"):
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)
                (folder / "score.mid").write_bytes(midi)
                if scoring:
                    try:
                        motif = quips.motif(e, data)
                        style = msg("score_" + (scoring.score or "custom_style"))
                        label = "" if no_title else f"{e.id}   /   {style}   /   {count}"
                        files = _scored(e, path, instrument, scoring, folder, staff, title, label, midi, motif)
                        return files, None if motif else msg("score_no_motif"), None
                    except soundtrack.Unavailable as exc:
                        warning = msg("score_fallback", exc)
                    except subprocess.SubprocessError as exc:
                        warning = msg("score_fallback", _renderer_error(exc))
                    except (OSError, EOFError, wave.Error, ValueError, KeyError, TypeError):
                        warning = msg("score_fallback", msg("score_error", "export"))
                try:
                    movie(folder, staff, title, subtitle, instrument, lines)
                    video = (folder / "share.mp4").read_bytes()
                except (OSError, subprocess.SubprocessError) as exc:
                    error = _renderer_error(exc)
                else:
                    # Count what actually appeared, after spacing, duplicate suppression and the finale.
                    supplied = {task["id"]: task.get("quip") for task in data["tasks"]}
                    built_in = sum(line != supplied[staff[i][2]] for i, line in lines)
                    return [(path, video)], warning, (len(lines), built_in)
        path = path.with_suffix(".svg")
    svg, _, _ = render(staff, title, subtitle)
    warning = "\n".join(filter(None, (msg("share_fallback", error) if error else None, warning)))
    return [(path, svg.encode()), (path.with_suffix(".mid"), midi)], warning, None


def _publish(files, replace):
    staged = []
    try:
        for dest, content in files:
            with NamedTemporaryFile(dir=dest.parent, prefix=".ensemble-share-", delete=False) as target:
                staged.append((Path(target.name), dest))
                target.write(content)
        for source, dest in staged:
            if replace:
                source.replace(dest)
            else:
                try:
                    os.link(source, dest)
                except FileExistsError:
                    raise EnsembleError(msg("share_exists", dest)) from None
            print(dest)
    finally:
        for source, _ in staged:
            source.unlink(missing_ok=True)


def run(e: Ensemble, output: str | None, instrument: str | None, no_title: bool, no_danmaku: bool,
        *, terminal=None, ask=False, reveal=False, scoring=None) -> int:
    path = Path(output or f"{e.id}.mp4").expanduser().absolute()
    if not path.name:
        raise EnsembleError(msg("share_format"))
    if not path.suffix:
        path = path.with_suffix(".mp4")
    if path.suffix.lower() not in (".mp4", ".svg"):
        raise EnsembleError(msg("share_format"))
    if scoring:
        if path.suffix.lower() != ".mp4":
            raise EnsembleError(msg("score_mp4"))
        if not scoring.yes and not sys.stdin.isatty():
            raise EnsembleError(msg("score_consent"))
        if output is None:
            for i in ([scoring.take] if scoring.take else [1, 2]):
                dest = path.with_stem(f"{path.stem}-{i}")
                if dest.exists():
                    raise EnsembleError(msg("share_exists", dest))
    if not scoring and output is None and path.exists():
        raise EnsembleError(msg("share_exists", path))
    instrument = instrument or play.chosen_instrument()
    data = e.tasks()
    if not play.staff(e, data):
        raise EnsembleError(msg("play_empty"))
    missing = set(quips.missing(e, data))
    need_cover = scoring and ask and not quips.motif(e, data)
    counts = (0 if scoring or no_danmaku or path.suffix.lower() == ".svg" else len(missing - {"title"}),
              int(not no_title and "title" in missing))
    notice = None
    try:
        who = ops.who_is(e, terminal)
        if (any(counts) or need_cover) and who != CONDUCTOR:
            if ask:
                notice = _ask(e, counts, need_cover)
            elif who is None:
                notice = msg("share_tip", *counts)
        files, warning, rendered = _render(e, path, instrument, no_title, no_danmaku, scoring)
        if rendered and ask:
            notice = " ".join(filter(None, (notice, msg("share_template_count", *rendered))))
        with e.lock():
            if output is None:
                for dest, _ in files:
                    if dest.exists():
                        raise EnsembleError(msg("share_exists", dest))
            _publish(files, replace=output is not None)
        if notice:
            print(notice, file=sys.stderr)
        if warning:
            print(warning, file=sys.stderr)
        if reveal:
            revealed = files[:1] if scoring and files[0][0].suffix.lower() == ".mp4" else files
            subprocess.run(["open", "-R", *(str(dest) for dest, _ in revealed)], check=True)
        return 0
    except (OSError, subprocess.CalledProcessError) as exc:
        raise EnsembleError(msg("share_failed", exc)) from exc
