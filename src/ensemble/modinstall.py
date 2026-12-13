"""把包内的合奏看板安装到 Herdr app 的配置目录。"""
from __future__ import annotations

import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .messages import msg
from .store import EnsembleError


def _source() -> Path:
    # 可编辑安装时 Python 从 src/ensemble 导入，直接使用正在编辑的 mod。
    package = Path(__file__).resolve().parent
    bundled = package / "mod"
    if bundled.is_dir():
        return bundled
    return package.parents[1] / "herdr-mod/mods/ensemble"


def _files(root: Path) -> dict[Path, Path]:
    return {p.relative_to(root): p for p in root.rglob("*") if p.is_file() or p.is_symlink()}


def run(*, install: bool, force: bool = False) -> int:
    home = Path(os.environ.get("HERDR_APP_HOME") or "~/.config/herdr-app").expanduser()
    if not home.is_dir():
        raise EnsembleError(msg('home_missing', home))
    target = home / "mods/ensemble"
    source = _source()
    files = {k: v for k, v in _files(source).items() if k.parts[0] in ("main.js", "mod.json", "assets")}
    if not all((source / name).is_file() for name in ("main.js", "mod.json")) or not (source / "assets").is_dir():
        raise EnsembleError(msg('mod_incomplete'))

    exists = target.exists() or target.is_symlink()
    current = _files(target) if target.is_dir() else {}
    # herdr-app check 自己会在 mod 目录生成类型声明和编辑器配置。
    for generated in ("gpui-kit.d.ts", "herdr.d.ts", "jsconfig.json"):
        current.pop(Path(generated), None)
    changed = sorted(k for k in files.keys() | current.keys()
                     if k not in files or k not in current or current[k].is_symlink()
                     or files[k].read_bytes() != current[k].read_bytes())
    if not exists:
        status = msg('mod_missing', target)
    elif changed:
        status = msg('mod_changed', target) + "\n".join(f"  {k}" for k in changed)
    else:
        status = msg('mod_matches', target)
    if not install:
        print(status)
        return 0
    if exists and changed and not force:
        raise EnsembleError(msg('mod_force', status))
    if changed:
        target.parent.mkdir(exist_ok=True)
        # 先准备完整目录，避免 Herdr 加载到只复制了一半的 mod。
        with TemporaryDirectory(dir=target.parent, prefix=".ensemble-") as tmp:
            staged = Path(tmp) / "ensemble"
            for relative, path in files.items():
                dest = staged / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)
            if exists:
                backup = home / f"ensemble-backup-{datetime.now():%Y%m%d-%H%M%S-%f}"
                target.rename(backup)
                print(msg('mod_backup', backup))
            staged.rename(target)
        print(msg('mod_installed', target))
    else:
        print(status)

    app = shutil.which("herdr-app")
    code = 0
    if app:
        result = subprocess.run([app, "check", str(target)], capture_output=True, text=True)
        code = result.returncode
        print(f"herdr-app check {msg('failed') if code else msg('passed')}")
        for output in (result.stdout, result.stderr):
            if output:
                print(output.rstrip())
    else:
        print(msg('mod_unchecked'))
    print(msg('mod_open'))
    return code
