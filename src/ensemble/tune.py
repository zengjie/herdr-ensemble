"""Each ensemble's own tune, worked out from what happened in it.

`ens play`, `ens share` and the board staff all take their notes from here. The board cannot run
Python, so `write()` keeps a small `score.json` in the ensemble's state folder; the board reads only
that file for pitches. Everything in it can be recomputed from tasks.json, members.json and
board.jsonl, so an old ensemble gets its tune the same way as a new one.

The mapping. Musical first, informative second; no randomness at play time, no model:

1. Key. A hash of the ensemble id picks one of three all-natural pentatonic sets (C D E G A,
   F G A C D or G A B D E) and one of its five notes as the home note, so there are fifteen modes
   and no accidentals on the staff; the sharp stays reserved for a returned task. The same hash
   picks the starting degree (home, one or two scale steps above it) and the contour of each
   phrase (arch, descent, wave or valley) and how wide it swings (two or three scale steps).
2. Phrases. Tasks are taken in task-number order, dropped ones left out. A new phrase starts at the
   first task briefed after the scope changed (`scope` or `reopen` post) or a conductor took over
   (`conductor_back`). Long stretches are cut into phrases of eight to ten notes. Phrases inside a
   stretch alternate between ending on the second stable note (a half cadence) and the home note;
   the last phrase of a stretch, and so the whole tune, ends on the home note. A tune with one or
   two tasks is still one phrase that ends on home.
3. Pitch per task. The phrase contour sets a target; the member who did the task shifts it by one
   scale step up, none or down (a hash of the member's name, so a member keeps a register); a
   `hard` task leans up a step; a `review` or `look` task repeats the previous note, like an echo;
   a small hash of the task id adds a step of variation. A task that was ever returned becomes the
   upper neighbour of the previous note and the next note steps back. Leaps are at most two scale
   steps and a leap is followed by a step back the other way. The range is D4 to G5, on the staff.
4. Length per accepted task, from brief to acceptance: under 15 minutes an eighth, under an hour a
   quarter, longer a half note. A phrase end is held at least a quarter, the last note a half.
   Before a task that was briefed after work paused (30 minutes since the last brief or
   acceptance) there is an eighth rest; after three hours, a quarter rest.
5. Tasks still in progress or not started keep the old lengths that show their state (half note
   doing, quarter waiting for review, half with a sharp when returned, whole note not started);
   their pitch comes from the same walk, so a task keeps its pitch when it is accepted.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime

from .store import Ensemble

VERSION = 1
FILE = "score.json"
# Staff position: 0 is the bottom line (E4), each step a line or a space.
_LETTERS = "EFGABCD"
_SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_SETS = ("CDEGA", "FGACD", "GABDE")
LOW, HIGH = -1, 9  # D4 .. G5
_SHAPES = ("arch", "descent", "wave", "valley")
_BOUNDARY = ("scope", "reopen", "conductor_back")
PHRASE = 8
MIN_PHRASE = 4
SHORT, MEDIUM = 15 * 60, 60 * 60
PAUSE, LONG_PAUSE = 30 * 60, 3 * 60 * 60


def _hash(*parts: str) -> int:
    return int.from_bytes(hashlib.sha256("\0".join(parts).encode()).digest()[:8], "big")


def letter(pos: int) -> str:
    return _LETTERS[pos % 7]


def midi_key(pos: int) -> int:
    """MIDI note number of a natural note at a staff position (0 is E4 = 64)."""
    i = pos % 7
    return 60 + _SEMITONES[_LETTERS[i]] + 12 * (pos // 7) + (12 if i >= 5 else 0)


class Key:
    def __init__(self, ensemble_id: str):
        h = _hash("tune", ensemble_id)
        self.notes = _SETS[h % 3]
        self.home = self.notes[(h // 3) % 5]
        self.start = (h // 15) % 3
        self.shape = _SHAPES[(h // 45) % 4]
        self.swing = 2 + (h // 180) % 2
        self.positions = [p for p in range(LOW, HIGH + 1) if letter(p) in self.notes]
        homes = [i for i, p in enumerate(self.positions) if letter(p) == self.home]
        middle = (len(self.positions) - 1) / 2
        # The home note nearest the middle of the range; the contour swings away from the nearer edge.
        self.centre = min(homes, key=lambda i: (abs(i - middle), i))
        self.lift = 1 if len(self.positions) - 1 - self.centre >= self.centre else -1
        self.homes = homes
        # The second stable note: a fifth above home when the set has it, otherwise two steps up.
        fifth = _LETTERS[(_LETTERS.index(self.home) + 4) % 7]
        second = fifth if fifth in self.notes else self.notes[(self.notes.index(self.home) + 2) % 5]
        self.seconds = [i for i, p in enumerate(self.positions) if letter(p) == second]

    def name(self) -> str:
        return f"{self.home} in {'-'.join(self.notes)} pentatonic"


def _contour(shape: str, t: float) -> float:
    if shape == "arch":
        return math.sin(math.pi * t)
    if shape == "descent":
        return 1 - t
    if shape == "wave":
        return 0.7 * math.sin(2 * math.pi * t)
    return -0.6 * math.sin(math.pi * t)  # valley


def _time(text) -> float | None:
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").timestamp()
    except (TypeError, ValueError):
        return None


def _number(task: dict) -> int:
    tail = str(task["id"]).split("-")[-1]
    return int(tail) if tail.isdigit() else 0


def _phrases(n: int, cuts: list[int]) -> list[tuple[int, int, int, bool]]:
    """(start, end, index in its stretch, ends the stretch) for every phrase, end exclusive."""
    out = []
    edges = [0]
    for c in sorted(set(cuts)):
        # A scope that changed again within a few tasks does not get a phrase of its own.
        if c - edges[-1] >= MIN_PHRASE and n - c >= MIN_PHRASE:
            edges.append(c)
    edges.append(n)
    for a, b in zip(edges, edges[1:]):
        count = max(1, round((b - a) / PHRASE)) if b - a >= PHRASE else 1
        size = (b - a) / count
        starts = [a + round(i * size) for i in range(count)] + [b]
        for i, (s, t) in enumerate(zip(starts, starts[1:])):
            out.append((s, t, i, i == count - 1))
    return out


def compute(tasks: list[dict], members: dict, posts: list[dict], ensemble_id: str) -> dict:
    """{task id: (staff position, beats when accepted, rest before it in beats)} plus the key."""
    key = Key(ensemble_id)
    live = sorted((k for k in tasks if k.get("state") != "dropped"), key=_number)
    seq_time = {p["seq"]: _time(p.get("time")) for p in posts if "seq" in p}
    accepted_at: dict[str, float] = {}
    returns: dict[str, int] = {}
    boundaries: list[int] = []
    for p in posts:
        kind = p.get("kind")
        if kind == "accept" and p.get("task"):
            t = _time(p.get("time"))
            if t is not None:
                accepted_at[p["task"]] = t
        elif kind == "return" and p.get("task"):
            returns[p["task"]] = returns.get(p["task"], 0) + 1
        elif kind in _BOUNDARY:
            boundaries.append(p["seq"])
    briefed = [k.get("brief_seq") for k in live]
    cuts = []
    for b in boundaries:
        # The first task briefed after the boundary starts a new phrase.
        later = [i for i, s in enumerate(briefed) if isinstance(s, int) and s > b]
        if later:
            cuts.append(min(later, key=lambda i: briefed[i]))

    n = len(live)
    pitch = [0] * n
    beats = [0.5] * n
    rest = [0.0] * n
    top = len(key.positions) - 1
    for start, end, index, final in _phrases(n, cuts):
        length = end - start
        # Alternate cadences inside a stretch; the stretch always ends at home.
        full = final or index % 2 == 1
        goals = key.homes if full else key.seconds
        back_to = None
        for j in range(start, end):
            k = live[j]
            t = (j - start) / (length - 1) if length > 1 else 1.0
            prev = pitch[j - 1] if j > start else None
            before_prev = pitch[j - 2] if j > start + 1 else None
            owner = k.get("owner") or ""
            role = (members.get(owner) or {}).get("member_role") or ""
            returned = bool(returns.get(k["id"]))
            jitter = (-1, 0, 0, 1)[_hash(ensemble_id, str(k["id"])) % 4]
            register = (-1, 0, 1)[_hash("voice", owner) % 3] if owner else 0
            if prev is None and j == end - 1:
                note = min(goals, key=lambda g: (abs(g - key.centre), g))
            elif prev is None:
                # Each phrase opens near the starting degree, in the member's register.
                note = key.centre + key.lift * key.start + register
            elif j == end - 1:
                # Cadence: the goal nearest the previous note.
                note = min(goals, key=lambda g: (abs(g - prev), g))
            elif back_to is not None:
                note = back_to
            elif before_prev is not None and abs(prev - before_prev) >= 2:
                # After a leap, one step back the other way.
                note = prev - 1 if prev > before_prev else prev + 1
            elif returned:
                note = prev + 1 if prev < top else prev - 1
            elif role in ("review", "look"):
                note = prev
            else:
                target = key.centre + key.lift * (key.start * (1 - t) + key.swing * _contour(key.shape, t))
                note = round(target + register + jitter + (1 if role == "hard" else 0))
                note = max(prev - 2, min(prev + 2, note))
            if j == end - 2 and length > 2:
                # Approach the cadence from a step away.
                goal = min(goals, key=lambda g: abs(g - note))
                note = max(goal - 1, min(goal + 1, note))
            note = max(0, min(top, note))
            back_to = prev if returned and prev is not None and j < end - 2 and back_to is None else None
            pitch[j] = note

            brief = seq_time.get(k.get("brief_seq"))
            done = accepted_at.get(k["id"])
            took = done - brief if brief is not None and done is not None else 0
            beats[j] = 0.5 if took < SHORT else 1.0 if took < MEDIUM else 2.0
            if j == end - 1:
                beats[j] = max(beats[j], 2.0 if final else 1.0)
            if brief is not None and j:
                before = [x for i in range(j) for x in (seq_time.get(briefed[i]), accepted_at.get(live[i]["id"]))
                          if x is not None and x <= brief]
                if before:
                    gap = brief - max(before)
                    rest[j] = 1.0 if gap >= LONG_PAUSE else 0.5 if gap >= PAUSE else 0.0
    notes = {k["id"]: [key.positions[pitch[i]], beats[i], rest[i]] for i, k in enumerate(live)}
    return {"version": VERSION, "key": key.name(), "notes": notes}


def of(e: Ensemble, data: dict | None = None) -> dict:
    return compute((data or e.tasks())["tasks"], e.members(), e.posts(), e.id)


def write(e: Ensemble, data: dict | None = None) -> dict:
    """Rewrite score.json for the board. Callers hold the lock or own the folder."""
    score = of(e, data)
    path = e.path / FILE
    try:
        if json.loads(path.read_text()) == score:
            return score
    except (OSError, ValueError):
        pass
    e._write(FILE, score)
    return score
