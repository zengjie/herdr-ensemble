"""ens play：把看板上那行五线谱奏出来。

谱上每个音符的高低由任务编号决定（MELODY，看板的 main.js 里有同一份），所以听到的和看到的是同一段旋律：
已通过的任务是四个一组的八分音符；正在做的是二分音符，做完等检查的是四分音符，退回修改的带升号；
还没人接的是全音符。

播放不写任何文件：MIDI 在内存里拼好，经命令行参数交给 osascript，由 macOS 自带的乐器音色库发声。
"""
from __future__ import annotations

import base64
import shutil
import struct
import subprocess
import sys

from .messages import msg
from .store import CONDUCTOR, Ensemble, EnsembleError, state_root

# 谱上的位置：0 是第一线（E4），每加 1 上移半格。这一段只用 C 大调五声音阶里的音，怎么接都不刺耳。
# 四个一组，对应谱上一根横梁；三十二个音之后从头再来。看板 main.js 里的 MELODY 必须和它一字不差。
MELODY = [0, 2, 3, 5, 3, 2, 3, 5, 6, 5, 3, 2, 3, 5, 6, 7, 9, 7, 6, 5, 6, 7, 5, 3, 2, 3, 5, 3, 2, 0, -1, 0]
_KEYS = {-1: 62, 0: 64, 1: 65, 2: 67, 3: 69, 4: 71, 5: 72, 6: 74, 7: 76, 8: 77, 9: 79}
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


def position(task_id: str) -> int:
    """任务在谱上的位置。"""
    try:
        n = int(task_id.split("-")[-1])
    except ValueError:
        n = 1
    return MELODY[(n - 1) % len(MELODY)]


def staff(e: Ensemble, data=None) -> list[tuple[int, str, str]]:
    """按谱从左到右的 (位置, 状态, 编号)，保留升号前的位置供绘图。"""
    number = lambda k: int(k["id"].split("-")[-1]) if k["id"].split("-")[-1].isdigit() else 0
    live = sorted((k for k in (data or e.tasks())["tasks"] if k["state"] != "dropped"), key=number)
    out = []
    for k in live:
        if k["state"] == "accepted":
            out.append((position(k["id"]), "accepted", k["id"]))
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
        state = min((k["state"] for k in tasks), key=rank.get)
        out.append((position(tasks[0]["id"]), state, tasks[0]["id"]))
    waiting = [k for k in live if k["state"] == "open"]
    for k in waiting[:_OPEN_LIMIT]:
        out.append((position(k["id"]), "open", k["id"]))
    return out


def score(staff_notes: list[tuple[int, str, str]]) -> list[tuple[int, float, int, bool]]:
    """按谱从左到右：(MIDI 音高, 几拍, 力度, 是不是一组的第一个音)。"""
    out = []
    for i, (pos, state, _) in enumerate(staff_notes):
        pitch = _KEYS[pos] + (state == "returned")
        if state == "accepted":
            first = i % 4 == 0
            out.append((pitch, 0.5, 76 if first else 62, first))
        elif state == "open":
            out.append((pitch, 4.0, 50, True))
        else:
            out.append((pitch, 1.0 if state == "reported" else 2.0, 84, True))
    return out


def notes(e: Ensemble) -> list[tuple[int, float, int, bool]]:
    return score(staff(e))


def _vlq(n: int) -> bytes:
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    return bytes(reversed(out))


def midi(score: list[tuple[int, float, int, bool]], instrument: str) -> bytes:
    """一条音轨的标准 MIDI 文件。每组的第一个音上换一次延音踏板，前一组的余音不会糊进下一组。"""
    track = b"\x00\xff\x51\x03" + struct.pack(">I", 60_000_000 // TEMPO)[1:]
    track += b"\x00" + bytes([0xC0, INSTRUMENTS[instrument]])
    track += b"\x00" + bytes([0xB0, 91, 70])  # 混响
    for pitch, beats, velocity, first in score:
        if first:
            track += b"\x00" + bytes([0xB0, 64, 0]) + b"\x00" + bytes([0xB0, 64, 127])
        track += b"\x00" + bytes([0x90, pitch, velocity])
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
