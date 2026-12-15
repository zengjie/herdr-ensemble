"""把包内的合奏看板安装到 Herdr app 的配置目录。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .messages import environment_language, language, msg
from .store import EnsembleError

GENERATED = {"gpui-kit.d.ts", "herdr.d.ts", "jsconfig.json"}
DIRECTORY = "directory"


def _source() -> Path:
    # 可编辑安装时 Python 从 src/ensemble 导入，直接使用正在编辑的 mod。
    package = Path(__file__).resolve().parent
    bundled = package / "mod"
    if bundled.is_dir():
        return bundled
    return package.parents[1] / "herdr-mod/mods/ensemble"


def _mode(path: Path) -> int:
    try:
        return path.lstat().st_mode
    except FileNotFoundError:
        return 0


def _absolute(path: Path) -> Path:
    path = Path(os.path.abspath(path))
    # macOS exposes its system temporary directories through these aliases.
    if sys.platform == "darwin" and path.parts[1:2] in (("var",), ("tmp",)):
        alias = Path("/", path.parts[1])
        if alias.is_symlink() and os.readlink(alias) == f"private/{alias.name}":
            return Path("/private", *path.parts[1:])
    return path


def _safe_path(path: Path, *, directory: bool = False) -> Path:
    path = _absolute(path)
    for parent in reversed(path.parents):
        if (mode := _mode(parent)) and not stat.S_ISDIR(mode):
            raise EnsembleError(msg("install_path_conflict", parent))
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (mode := _mode(path)) and not expected(mode):
        raise EnsembleError(msg("install_path_conflict", path))
    return path


def _read(path: Path) -> bytes | None:
    path = _safe_path(path)
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _receipt(path: Path) -> tuple[bytes | None, dict[str, str]]:
    raw = _read(path)
    if raw is None:
        return None, {}
    try:
        record = json.loads(raw)
        hashes = record["files"]
        if record["version"] == 1 and isinstance(hashes, dict) and all(
            isinstance(value, str) for value in hashes.values()
        ):
            return raw, hashes
    except (ValueError, KeyError, TypeError):
        pass
    raise EnsembleError(msg("install_receipt_conflict", path))


def _receipt_bytes(hashes: dict[str, str]) -> bytes:
    return (json.dumps({"version": 1, "files": hashes}, sort_keys=True) + "\n").encode()


def _backup_path(path: Path) -> Path:
    return path.with_name(f"{path.name}-backup-{datetime.now():%Y%m%d-%H%M%S-%f}")


def _write(path: Path, old: bytes | None, new: bytes | None, backup: Path | None = None) -> None:
    if _read(path) != old:
        raise EnsembleError(msg("install_plan_changed", path))
    if new is None:
        path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        try:
            staged.write(new)
            staged.close()
            if old is not None:
                os.chmod(staged.name, stat.S_IMODE(_mode(path)))
            if backup is not None:
                with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as copy:
                    copy.write(old)
            if _read(path) != old:
                raise EnsembleError(msg("install_plan_changed", path))
            os.replace(staged.name, path)
        finally:
            Path(staged.name).unlink(missing_ok=True)


def _tree(root: Path, *, bundled: bool = False) -> dict[str, str]:
    result = {}
    for path in sorted(root.iterdir()):
        if bundled and path.name not in {"main.js", "mod.json", "assets"}:
            continue
        mode = _mode(path)
        if stat.S_ISDIR(mode):
            result[path.name] = DIRECTORY
            result.update({f"{path.name}/{name}": value for name, value in _tree(path).items()})
        elif stat.S_ISREG(mode):
            result[path.name] = _hash(path.read_bytes())
        else:
            raise EnsembleError(msg("install_path_conflict", path))
    return result


def _installed(target: Path) -> dict[str, str] | None:
    _safe_path(target, directory=True)
    if not target.is_dir():
        return None
    files = _tree(target)
    return {name: value for name, value in files.items() if name not in GENERATED or value == DIRECTORY}


@dataclass
class Plan:
    target: Path
    source: Path
    current: dict[str, str] | None
    desired: dict[str, str]
    changed: list[str]
    status: str
    app: str | None
    receipt: Path
    old_receipt: bytes | None
    backup: Path | None


def plan(*, install: bool, force: bool = False) -> Plan:
    home = _safe_path(Path(os.environ.get("HERDR_APP_HOME") or "~/.config/herdr-app").expanduser(),
                      directory=True)
    if not home.is_dir():
        raise EnsembleError(msg("home_missing", home))
    target = home / "mods/ensemble"
    source = _source()
    desired = _tree(source, bundled=True) if source.is_dir() else {}
    if (not all(desired.get(name) not in (None, DIRECTORY) for name in ("main.js", "mod.json"))
            or desired.get("assets") != DIRECTORY):
        raise EnsembleError(msg("mod_incomplete"))

    current = _installed(target)
    actual = current or {}
    changed = sorted(name for name in desired.keys() | actual.keys() if desired.get(name) != actual.get(name))
    if current is None:
        status = msg("mod_missing", target)
    elif changed:
        status = msg("mod_changed", target) + "\n".join(f"  {name}" for name in changed)
    else:
        status = msg("mod_matches", target)

    receipt = home / ".ensemble-mod-install.json"
    old_receipt, previous = _receipt(receipt) if install else (None, {})
    known = old_receipt is not None and actual == previous
    if install and current is not None and changed and not known and not force:
        raise EnsembleError(msg("mod_force", status))
    backup = _backup_path(home / "ensemble") if current is not None and changed else None
    return Plan(target, source, current, desired, changed, status, shutil.which("herdr-app"),
                receipt, old_receipt, backup)


def _old_backups(p: Plan) -> list[Path]:
    home = p.target.parents[1]
    backups = {path for path in home.glob("ensemble-backup-*")
               if re.fullmatch(r"ensemble-backup-[0-9]{8}-[0-9]{6}-[0-9]{6}", path.name)
               and stat.S_ISDIR(_mode(path))}
    if p.backup is not None:  # 预览时还没把旧目录移过去。
        backups.add(p.backup)
    return sorted(backups, reverse=True)[3:]


def preview(p: Plan) -> None:
    print(p.status)
    if p.backup is not None:
        print(msg("install_preview_backup", p.target, p.backup))
    if p.changed:
        print(msg("install_preview_write", p.target))
    if p.old_receipt != _receipt_bytes(p.desired):
        print(msg("install_preview_write", p.receipt))
    print(msg("mod_preview_check", p.target) if p.app else msg("mod_unchecked"))
    for path in _old_backups(p):
        print(msg("install_preview_remove", path))


def apply(p: Plan) -> None:
    if _installed(p.target) != p.current or _read(p.receipt) != p.old_receipt:
        raise EnsembleError(msg("install_plan_changed", p.target))
    if p.changed:
        p.target.parent.mkdir(exist_ok=True)
        # 先准备完整目录，避免 Herdr 加载到只复制了一半的 mod。
        with TemporaryDirectory(dir=p.target.parent, prefix=".ensemble-") as tmp:
            staged = Path(tmp) / "ensemble"
            staged.mkdir()
            for relative, value in p.desired.items():
                dest = staged / relative
                if value == DIRECTORY:
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    data = _read(p.source / relative)
                    if data is None:
                        raise EnsembleError(msg("install_plan_changed", p.source / relative))
                    dest.write_bytes(data)
            if _tree(staged) != p.desired or _installed(p.target) != p.current:
                raise EnsembleError(msg("install_plan_changed", p.target))
            if p.backup is not None:
                p.target.rename(p.backup)
            try:
                staged.rename(p.target)
            except OSError:
                if p.backup is not None and not _mode(p.target):
                    p.backup.rename(p.target)
                raise
        if p.backup is not None:
            print(msg("mod_backup", p.backup))
        print(msg("mod_installed", p.target))
    else:
        print(p.status)
    new_receipt = _receipt_bytes(p.desired)
    if p.old_receipt != new_receipt:
        _write(p.receipt, p.old_receipt, new_receipt)


def check(p: Plan) -> int:
    code = 0
    if p.app:
        try:
            result = subprocess.run([p.app, "check", str(p.target)], capture_output=True, text=True)
            code = result.returncode
            print(f"herdr-app check {msg('failed') if code else msg('passed')}")
            for output in (result.stdout, result.stderr):
                if output:
                    print(output.rstrip())
        except OSError as err:
            print(err, file=sys.stderr)
            code = 1
        if code:
            print(msg("mod_check_left_installed", p.target), file=sys.stderr)
    else:
        print(msg("mod_unchecked"))
    if not code:
        zh = (language.get() or environment_language()) == "zh"
        for path in _old_backups(p):
            try:
                shutil.rmtree(path)
            except OSError as err:
                print(f"{path}: {err}", file=sys.stderr)
            else:
                print(msg("setup_removed", "保留最近三份看板备份" if zh else "Keeping the three newest board backups", path))
    print(msg("mod_open"))
    return code


def run(*, install: bool, force: bool = False, dry_run: bool = False) -> int:
    p = plan(install=install, force=force)
    if not install:
        print(p.status)
    elif dry_run:
        preview(p)
    else:
        apply(p)
        return check(p)
    return 0
