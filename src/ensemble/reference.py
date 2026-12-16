"""README 的命令参考表由 cli.py 里的命令定义生成。

每条命令的说明（中英两份）写在 cli.py 里定义这条命令的地方，用 reference() 挂在它的 parser 上。
这个模块把它们按表格的顺序排好，重写两份 README 里两对标记之间的表格：

    uv run python -m ensemble.reference          # 重写
    uv run python -m ensemble.reference --check  # 只检查，不一致时退出码 1

两张表各一对标记，形如 <!-- ens-reference:everyday:start --> 和 <!-- ens-reference:everyday:end -->。
表格顺序按 rank 从小到大；rank 相同的按 cli.py 里定义的先后。新命令选一个夹在前后两条之间的 rank，
不用改别的行，所以几个人同时加命令时不会在同一处冲突。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

SECTIONS = ("everyday", "advanced")
HEADER = {
    "en": "| Command | What it does |\n|:--|:--|",
    "zh": "| 命令 | 它做什么 |\n|:--|:--|",
}
READMES = {"en": "README.md", "zh": "README.zh-CN.md"}


def reference(parser: argparse.ArgumentParser, section: str, rank: int, *,
              en: tuple[str, str], zh: tuple[str, str]) -> None:
    """给这条命令在命令参考表里加一行。en、zh 各是（命令写法, 它做什么），都是 Markdown，表格里的 | 写成 \\|。"""
    assert section in SECTIONS, section
    parser.__dict__.setdefault("ens_reference", []).append(
        {"section": section, "rank": rank, "en": en, "zh": zh})


def rows(parser: argparse.ArgumentParser) -> list[dict]:
    """从 ens 的 parser 树里收集所有行，按 cli.py 里定义的先后。"""
    found = list(parser.__dict__.get("ens_reference", []))
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            seen = set()
            for child in action.choices.values():
                if id(child) not in seen:  # 别名指向同一个 parser
                    seen.add(id(child))
                    found.extend(rows(child))
    return found


def table(lang: str, section: str, parser: argparse.ArgumentParser | None = None) -> str:
    if parser is None:
        from .cli import build_parser
        parser = build_parser()
    picked = [r for r in rows(parser) if r["section"] == section]
    ordered = sorted(enumerate(picked), key=lambda pair: (pair[1]["rank"], pair[0]))
    lines = [HEADER[lang]] + [f"| {r[lang][0]} | {r[lang][1]} |" for _, r in ordered]
    return "\n".join(lines)


def _markers(section: str) -> tuple[str, str]:
    return f"<!-- ens-reference:{section}:start -->", f"<!-- ens-reference:{section}:end -->"


def render(text: str, lang: str, parser: argparse.ArgumentParser | None = None) -> str:
    """把一份 README 里每对标记之间的内容换成生成的表格。"""
    if parser is None:
        from .cli import build_parser
        parser = build_parser()
    for section in SECTIONS:
        start, end = _markers(section)
        if text.count(start) != 1 or text.count(end) != 1 or text.index(start) > text.index(end):
            raise ValueError(f"{start} … {end} must appear once, in this order")
        head, rest = text.split(start)
        _, tail = rest.split(end)
        text = f"{head}{start}\n{table(lang, section, parser)}\n{end}{tail}"
    return text


def main(argv: list[str] | None = None) -> int:
    from .cli import build_parser
    from .messages import using_language

    args = argv if argv is not None else sys.argv[1:]
    check = "--check" in args
    root = Path(__file__).resolve().parents[2]
    stale = []
    for lang, name in READMES.items():
        path = root / name
        with using_language("en"):  # 帮助文字的语言不影响表格，固定下来免得随环境变
            new = render(path.read_text(), lang, build_parser())
        if new != path.read_text():
            stale.append(name)
            if not check:
                path.write_text(new)
    if check and stale:
        print("Command reference out of date in " + ", ".join(stale)
              + ". Run: uv run python -m ensemble.reference", file=sys.stderr)
        return 1
    for name in stale:
        print(f"Rewrote the command reference in {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
