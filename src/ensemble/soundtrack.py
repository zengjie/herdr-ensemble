"""Opt-in scoring. Each provider call runs in a fresh private directory."""
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import wave
from functools import partial
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .messages import language, msg
from .store import state_root

STYLES = {
    "lofi": ("Warm instrumental lo-fi arrangement. Start with the supplied pentatonic melody, "
             "keep its pitch contour and phrasing clearly audible on mellow keys, and build warm bass, "
             "soft brushed drums and gentle chords around it. Repeat the theme with a short variation and a clean ending."),
    "chamber": ("Light instrumental chamber arrangement. State the supplied pentatonic melody clearly on "
                "pizzicato strings and flute, preserving the note order and phrasing. Add delicate string "
                "counterpoint, airy woodwinds, a short variation and a gentle cadence."),
}


ART = {
    "chamber": ("Light instrumental chamber music, pizzicato strings and flute, airy woodwinds and a gentle "
                "cadence translated into abstract lyrical watercolor on fine paper. Translucent sweeping ribbons "
                "of pearl ivory, soft gold and morning light floating in a deep malachite green space, delicate "
                "luminous botanical silhouettes, elegant negative space, graceful motion. No figures, no people, "
                "no lettering, no text, no musical notation."),
    "lofi": ("Abstract atmospheric lo-fi landscape, luminous peach sun hovering above layered indigo hills in "
             "blue twilight mist, solitary warm glints on the river, dreamy analog screen print, soft film grain, "
             "no text, no people"),
}


class Unavailable(Exception):
    pass


def provider():
    command = os.environ.get("ENSEMBLE_SCORE_PROVIDER")
    setting = state_root() / "score-provider"
    if command is None and setting.is_file():
        command = setting.read_text().strip()
    if not command or not Path(command).is_absolute():
        raise Unavailable(msg("score_install"))
    return command


def call(command, state, folder, *args, files=(), timeout=None):
    step = args[0]
    success = False
    try:
        result = subprocess.run([command, *args], cwd=folder, capture_output=True, text=True,
                                errors="replace", timeout=timeout or (300 if step == "resume" else 60))
    except subprocess.TimeoutExpired as exc:
        stdout = (exc.stdout or b"").decode(errors="replace")
        stderr = (exc.stderr or b"").decode(errors="replace")
        reason = msg("score_timeout")
    except OSError as exc:
        stdout, stderr = "", str(exc)
        reason = msg("score_install")
    else:
        success = result.returncode == 0
        stdout, stderr = result.stdout, result.stderr
        reason = msg({3: "score_login", 4: "score_budget"}.get(result.returncode, "score_error"), step)
    try:
        data = json.loads(stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        data = {}
    elif success:
        if step == "estimate":
            valid = isinstance(data.get("cost"), (float, int)) and "currency" in data and "seconds" in data
        elif step == "resume":
            valid = all((Path(folder) / name).is_file() for name in files)
        else:
            valid = isinstance(data.get("token"), str) and data["token"]
        if valid:
            return data

    token = args[1] if step == "resume" else data.get("token") or data.get("task_id")
    localized = data.get(language.get())
    lines = (stderr.strip() or ("" if localized else stdout.strip())).splitlines()
    details = [str(localized or reason)]
    if lines:
        details.append(lines[-1])
    if token:
        details.append(msg("score_token", token))
    with NamedTemporaryFile("w", dir=state, prefix="score-", suffix=".log", delete=False) as log:
        log.write(f"{step}\nstdout:\n{stdout}\nstderr:\n{stderr}\n")
    details.append(msg("score_log", log.name))
    raise Unavailable(" ".join(details))


def confirm(call, yes, music):
    with TemporaryDirectory() as folder:
        quote = call(folder, "estimate", *([] if music else ["--cover-only"]))
    print(msg("score_quote" if music else "score_art_quote", quote["cost"], quote["currency"],
              quote["seconds"]), file=sys.stderr, flush=True)
    if not yes:
        print(msg("score_confirm"), end=" ", file=sys.stderr, flush=True)
        if sys.stdin.readline().strip().lower() not in ("y", "yes", "是"):
            raise Unavailable(msg("score_cancel"))


def submit(call, folder, style, prompt, melody):
    melody()
    with TemporaryDirectory() as upload:
        # Rebuild a canonical PCM WAV with only fmt and data chunks.
        with wave.open(str(folder / "render.wav")) as source, wave.open(str(Path(upload) / "melody.wav"), "wb") as out:
            out.setparams(source.getparams())
            out.writeframes(source.readframes(source.getnframes()))
        return call(upload, "music", "--audio", "melody.wav", "--style", style, "--prompt", prompt)


def job(call, cache, kind, fresh, start):
    cache.mkdir(exist_ok=True)
    receipt = cache / "token"
    if fresh or not receipt.exists():
        token = start()["token"]
        pending = cache / "pending"
        pending.write_text(token)
        pending.replace(receipt)
    token = receipt.read_text()
    target = cache / hashlib.sha256(token.encode()).hexdigest()
    files = ["1.wav", "2.wav"] if kind == "music" else ["cover"]
    if not all((target / name).is_file() for name in files):
        print(msg("score_wait", kind), file=sys.stderr, flush=True)
        with TemporaryDirectory(dir=cache) as tmp:
            call(tmp, "resume", token, "--kind", kind, files=files)
            target.mkdir(exist_ok=True)
            for name in files:
                (Path(tmp) / name).replace(target / name)
    return [target / name for name in files]


def takes(e, folder, midi, options, melody, motif):
    command = provider()
    invoke = partial(call, command, e.path)
    mode = options.score or "custom"
    style = STYLES[options.score] if options.score else options.score_prompt + ". Instrumental. Keep the supplied melody."
    prompt = style + " No singing, humming or spoken words."
    visual = ART.get(options.score) or (
        "Abstract atmospheric artwork inspired by this music style: " + options.score_prompt +
        ". No lettering, no text, no people.")
    if motif:
        visual = motif + " " + visual
    # MIDI includes the instrument program and tempo, but no captions or identifiers.
    scores = e.path / "scores"
    key = hashlib.sha256(hashlib.sha256(midi).digest() + mode.encode() + b"\0" + prompt.encode()).hexdigest()
    cache = scores / key
    if not cache.exists():
        legacy_key = hashlib.sha256(midi + command.encode() + b"\0" + prompt.encode()).hexdigest()
        legacy = scores / legacy_key
        try:
            legacy.rename(cache)
        except OSError:
            # Another export may have created or migrated the cache first.
            if legacy.exists() and not cache.is_dir():
                raise
    cache.mkdir(parents=True, exist_ok=True)
    music = cache / "music"
    art = cache / hashlib.sha256(visual.encode()).hexdigest()
    with (cache / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        fresh = options.score_refresh
        if fresh or not (music / "token").exists() or not (art / "token").exists():
            confirm(invoke, options.yes, fresh or not (music / "token").exists())
        tracks = job(invoke, music, "music", fresh, lambda: submit(
            invoke, folder, mode, prompt, melody))
        with TemporaryDirectory() as tmp:
            cover, = job(invoke, art, "cover", fresh, lambda: invoke(
                tmp, "cover", "--prompt", visual, "--size", "1280x720"))
    return cover, [(i, file) for i, file in enumerate(tracks, 1) if options.take in (None, i)]
