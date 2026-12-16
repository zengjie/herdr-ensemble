"""README 和命令行保持同步：加了或删了命令、参数，没改两份 README，这里就会失败。"""
import argparse
import re
from pathlib import Path

import pytest

from ensemble.cli import build_parser

ROOT = Path(__file__).resolve().parent.parent
READMES = [ROOT / "README.md", ROOT / "README.zh-CN.md"]
DESIGNS = [ROOT / "docs/design.md", ROOT / "docs/design.zh-CN.md"]
PUBLIC_DOCS = [*READMES, *DESIGNS, ROOT / "herdr-mod/RECIPE.md"]
# 不写进 README 的子命令：目前没有。写进来的内部命令（deliver）也在命令参考里，所以不用例外。
NOT_DOCUMENTED: set[str] = set()
# README 里出现在 ens 命令行上、但不是 ens 自己参数的写法（例如 here-doc 的 `-`）。
TOP_LEVEL_FLAGS = {"-h", "--help", "--version"}


def _parser_tree():
    """{"new": {...选项}, "mod install": {...}}，只列出能直接运行的叶子命令。"""
    tree: dict[str, set[str]] = {}

    def walk(parser, prefix):
        subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        if not subs:
            tree[prefix] = {o for a in parser._actions for o in a.option_strings}
            return
        for sub in subs:
            for name, child in sub.choices.items():
                walk(child, f"{prefix} {name}".strip())

    walk(build_parser(), "")
    tree.pop("", None)
    return tree


def _code_pieces(text):
    """代码块里的每一行，和行内代码片段。"""
    pieces = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            pieces.append(line)
        else:
            pieces.extend(re.findall(r"`([^`]+)`", line))
    return pieces


def _commands_in(text):
    """README 里每一处 `ens ...`：返回（命令名，子命令，这条命令自己写的那段文字）。

    一行里有几条 ens 命令时，每条只取到下一条 ens 命令之前。
    """
    found = []
    for piece in _code_pieces(text):
        matches = list(re.finditer(r"\bens ([a-z]+)(?![\w-])(?: ([a-z]+)(?![\w-]))?", piece))
        for i, m in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(piece)
            found.append((m.group(1), m.group(2), piece[m.start():end]))
    return found


def _own_words(piece):
    """去掉引号里的文字、here-doc 和行尾注释，只剩命令自己写的词。"""
    piece = re.sub(r'"[^"]*"|\'[^\']*\'', " ", piece)
    return re.split(r"<<|\s#\s", piece)[0]


@pytest.fixture(scope="module")
def tree():
    return _parser_tree()


def test_every_command_is_in_the_reference_table(tree):
    top = {name.split()[0] for name in tree}
    for path in READMES:
        rows = re.findall(r"^\| `ens ([a-z][a-z-]*)(?: ([a-z]+))?", path.read_text(), re.M)
        listed = {a for a, _ in rows}
        missing = sorted(top - listed - NOT_DOCUMENTED)
        assert not missing, f"{path.name} 的命令参考里缺少：{missing}"
        nested = {f"{a} {b}" for a, b in rows if f"{a} {b}" in tree}
        for name in tree:
            if " " in name:
                assert name in nested, f"{path.name} 的命令参考里缺少：ens {name}"


def test_every_command_written_in_readme_exists(tree):
    top = {name.split()[0] for name in tree}
    for path in READMES:
        for name, sub, piece in _commands_in(path.read_text()):
            if name == "mod":
                assert sub is None or f"mod {sub}" in tree, f"{path.name} 里的 `{piece}` 不是 ens 的命令"
            else:
                assert name in top, f"{path.name} 里的 `{piece}` 不是 ens 的命令"


def test_every_option_written_next_to_a_command_exists(tree):
    for path in READMES:
        for name, sub, piece in _commands_in(path.read_text()):
            key = f"{name} {sub}" if name == "mod" and f"mod {sub}" in tree else name
            if key not in tree:
                continue
            known = tree[key] | TOP_LEVEL_FLAGS
            for flag in re.findall(r"(?<![\w-])(--?[a-zA-Z][\w-]*)", _own_words(piece)):
                assert flag in known, f"{path.name}：`{piece}` 里的 {flag} 不是 ens {key} 的参数"


def _headings(path):
    levels, in_fence = [], False
    for line in path.read_text().splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence and line.startswith("#"):
            levels.append(len(line) - len(line.lstrip("#")))
    return levels


def test_two_readmes_have_the_same_outline():
    english, chinese = (_headings(p) for p in READMES)
    assert english == chinese, f"标题层级不一致：\nREADME.md {english}\nREADME.zh-CN.md {chinese}"


def test_two_design_docs_have_the_same_outline():
    english, chinese = (_headings(p) for p in DESIGNS)
    assert english == chinese, f"标题层级不一致：\ndesign.md {english}\ndesign.zh-CN.md {chinese}"


def test_readmes_link_to_the_design_docs():
    assert "docs/design.md" in READMES[0].read_text()
    assert "docs/design.zh-CN.md" in READMES[1].read_text()


@pytest.mark.parametrize("path", PUBLIC_DOCS, ids=lambda p: p.name)
def test_documents_are_clean(path):
    text = path.read_text()
    assert not re.search(r"^\s*-{3,}\s*$", text, re.M), "不用 --- 分隔线"
    assert "/Users/" not in text and str(Path.home()) not in text, "不写本机路径"
    emoji = re.compile("[\U0001F300-\U0001FAFF☀-➿⭐⭕️]")
    assert not emoji.search(text), "不用 emoji"


def test_command_reference_matches_the_command_definitions():
    """命令参考表由 cli.py 里的 reference() 生成：uv run python -m ensemble.reference。"""
    from ensemble import reference
    from ensemble.messages import using_language

    with using_language("en"):
        parser = build_parser()
    for lang, path in zip(("en", "zh"), READMES):
        text = path.read_text()
        assert reference.render(text, lang, parser) == text, (
            f"{path.name} 的命令参考和 cli.py 里的说明不一致。改 cli.py 里这条命令旁边的 reference()，"
            "再运行 uv run python -m ensemble.reference，不要直接改表格")


def test_every_command_has_a_reference_row(tree):
    from ensemble import reference

    parser = build_parser()
    named = set()
    for row in reference.rows(parser):
        m = re.match(r"`ens (mod [a-z]+|[a-z][a-z-]*)", row["en"][0])
        if m:
            named.add(m.group(1))
    missing = sorted(set(tree) - named)
    assert not missing, f"这些命令在 cli.py 里没有 reference() 行：{missing}"


def test_a_hand_edit_is_overwritten_by_the_generator():
    from ensemble import reference

    text = READMES[0].read_text()
    edited = text.replace("| `ens tasks` |", "| `ens tasks --x` |", 1)
    assert edited != text
    assert reference.render(edited, "en") == text
