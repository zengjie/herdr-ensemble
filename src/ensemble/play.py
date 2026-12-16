"""ens play：把看板上那行五线谱奏出来。

每场合奏有自己的曲调：音高、时值和休止由 tune.py 按这场合奏里发生的事算出来（换算规则写在 tune.py 开头），
看板读 tune.write() 写下的 score.json 画同样的音高，所以听到的和看到的是同一段旋律。
已通过的任务按用时是八分、四分或二分音符；正在做的是二分音符，做完等检查的是四分音符，退回修改的带升号；
还没人接的是全音符。

播放不写任何文件：MIDI 在内存里拼好，经命令行参数交给 osascript，由 macOS 自带的乐器音色库发声。
"""
from __future__ import annotations

import base64
import shutil
import struct
import subprocess
import sys
from typing import NamedTuple

from . import tune
from .messages import msg
from .store import CONDUCTOR, Ensemble, EnsembleError, state_root

# General MIDI 的音色号。macOS 自带的音色库（gs_instruments.dls）里都有。
INSTRUMENTS = {"harp": 46, "piano": 0, "celesta": 8, "musicbox": 10, "vibes": 11, "marimba": 12, "guitar": 24, "flute": 73}
DEFAULT = "harp"
TEMPO = 104  # 每分钟多少个四分音符
_TICKS = 480
_OPEN_LIMIT = 4  # 还没人接的最多奏几个全音符；再多只是把同样的长音拖下去

_JXA = """
ObjC.import('AVFoundation');
function run(argv) {
  const data = $.NSData.alloc.initWithBase64EncodedStringOptions(argv[0], 0);
  const player = $.AVMIDIPlayer.alloc.initWithDataSoundBankURLError(data, $(), $());
  if (!player || player.isNil()) return 'failed';
  player.prepareToPlay;
  player.play($());
  delay(player.duration + 0.4);
  return 'ok';
}
"""


class StaffNote(NamedTuple):
    pos: int  # 谱上的位置：0 是第一线（E4），每加 1 上移半格
    state: str
    id: str
    beats: float  # 已通过的任务的时值；其他状态的时值由状态决定
    rest: float  # 这个音前面的休止，几拍


class Note(NamedTuple):
    pitch: int  # MIDI 音高
    beats: float
    velocity: int
    first: bool  # 一组的第一个音：换一次延音踏板，分享视频里横梁从这里起
    rest: float = 0.0


_STATE_BEATS = {"claimed": 2.0, "returned": 2.0, "reported": 1.0, "open": 4.0}


def staff(e: Ensemble, data=None) -> list[StaffNote]:
    """按谱从左到右的音符。位置是升号前的，供绘图。"""
    data = data or e.tasks()
    notes = tune.of(e, data)["notes"]
    number = lambda k: int(k["id"].split("-")[-1]) if k["id"].split("-")[-1].isdigit() else 0
    live = sorted((k for k in data["tasks"] if k["state"] != "dropped"), key=number)

    def note(k, state):
        pos, beats, rest = notes[k["id"]]
        if state != "accepted":
            beats, rest = _STATE_BEATS[state], 0.0
        return StaffNote(pos, state, k["id"], beats, rest)

    out = [note(k, "accepted") for k in live if k["state"] == "accepted"]
    # 正在奏的：一位在场成员一列，顺序和成员卡一样；离场成员留下的合成最后一列。一列一个音，取这一列最要紧的状态。
    members = e.members()
    order = [name for name, m in members.items() if name != CONDUCTOR and not m.get("dismissed")]
    columns: dict[str, list[dict]] = {}
    for k in live:
        if k["state"] in ("claimed", "reported", "returned"):
            columns.setdefault(k["owner"] if k.get("owner") in order else "~left", []).append(k)
    rank = {"returned": 0, "claimed": 1, "reported": 2}
    for key in sorted(columns, key=lambda name: order.index(name) if name in order else len(order)):
        tasks = columns[key]
        out.append(note(tasks[0], min((k["state"] for k in tasks), key=rank.get)))
    waiting = [k for k in live if k["state"] == "open"]
    out.extend(note(k, "open") for k in waiting[:_OPEN_LIMIT])
    return out


def score(staff_notes: list[StaffNote]) -> list[Note]:
    """按谱从左到右的音。已通过的音在每两拍的拍头、休止之后和长音上起一组。"""
    out = []
    clock = 0.0
    for i, n in enumerate(staff_notes):
        pitch = tune.midi_key(n.pos) + (n.state == "returned")
        clock += n.rest
        if n.state == "accepted":
            previous = staff_notes[i - 1] if i else None
            first = (previous is None or previous.state != "accepted" or previous.beats != 0.5
                     or n.beats != 0.5 or n.rest > 0 or clock % 2 == 0)
            out.append(Note(pitch, n.beats, 76 if first else 62, first, n.rest))
        elif n.state == "open":
            out.append(Note(pitch, n.beats, 50, True))
        else:
            out.append(Note(pitch, n.beats, 84, True))
        clock += n.beats
    return out


def notes(e: Ensemble) -> list[Note]:
    return score(staff(e))


def _vlq(n: int) -> bytes:
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    return bytes(reversed(out))


def midi(score: list[Note], instrument: str) -> bytes:
    """一条音轨的标准 MIDI 文件。每组的第一个音上换一次延音踏板，前一组的余音不会糊进下一组。"""
    track = b"\x00\xff\x51\x03" + struct.pack(">I", 60_000_000 // TEMPO)[1:]
    track += b"\x00" + bytes([0xC0, INSTRUMENTS[instrument]])
    track += b"\x00" + bytes([0xB0, 91, 70])  # 混响
    for pitch, beats, velocity, first, rest in score:
        wait = _vlq(int(rest * _TICKS))  # 休止：下一个事件晚这么久
        if first:
            track += wait + bytes([0xB0, 64, 0]) + b"\x00" + bytes([0xB0, 64, 127])
            wait = b"\x00"
        track += wait + bytes([0x90, pitch, velocity])
        track += _vlq(int(beats * _TICKS)) + bytes([0x80, pitch, 0])
    track += _vlq(_TICKS * 2) + bytes([0xB0, 64, 0]) + b"\x00\xff\x2f\x00"  # 最后一个音多留两拍余音
    return b"MThd" + struct.pack(">IHHH", 6, 0, 1, _TICKS) + b"MTrk" + struct.pack(">I", len(track)) + track


def chosen_instrument() -> str:
    """用户平时想用的音色：状态根目录下 instrument 文件里写的名字；没有这个文件或名字不认识时用竖琴。"""
    try:
        name = (state_root() / "instrument").read_text(encoding="utf-8").strip().lower()
    except OSError:
        return DEFAULT
    return name if name in INSTRUMENTS else DEFAULT


def run(e: Ensemble, *, instrument: str | None, as_midi: bool, save: bool = False) -> int:
    if save:
        if not instrument:
            raise EnsembleError(msg("play_save_needs"))
        (state_root() / "instrument").write_text(instrument + "\n", encoding="utf-8")
    instrument = instrument or chosen_instrument()
    score = notes(e)
    if not score:
        raise EnsembleError(msg("play_empty"))
    data = midi(score, instrument)
    if as_midi:
        if sys.stdout.isatty():
            raise EnsembleError(msg("play_midi_tty"))
        sys.stdout.buffer.write(data)
        return 0
    if sys.platform != "darwin" or shutil.which("osascript") is None:
        raise EnsembleError(msg("play_no_player"))
    r = subprocess.run(["osascript", "-l", "JavaScript", "-e", _JXA, base64.b64encode(data).decode()],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if r.returncode or r.stdout.strip() != "ok":
        raise EnsembleError(msg("play_failed", (r.stderr or r.stdout).strip()))
    return 0
