"""The settings store: which program, model and effort each role uses.

Two layers, both JSON files that the command line and the board read and write:

- defaults for new ensembles: ``<state root>/settings.json``
- this ensemble: ``<state root>/<id>/settings.json``, copied from the defaults when the ensemble starts

An ensemble without its own file (one started before this store existed) reads the defaults.
Changing either file affects members added later, never members already present.
"""
from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from pathlib import Path

from . import agents, roles
from .hc import _PRESET_APPS
from .messages import msg
from .store import CONDUCTOR, Ensemble, EnsembleError, state_root

VERSION = 1
FILE = "settings.json"
TEAM_ROLES = ("conductor", *roles.ROLES)
TEAM_FIELDS = ("agent", "model", "effort")
DEFAULT = "default"
ENSEMBLE = "ensemble"


def defaults_path() -> Path:
    return state_root() / FILE


def ensemble_path(e: Ensemble) -> Path:
    return e.path / FILE


def empty() -> dict:
    return {"version": VERSION, "team": {}, "options": {}}


def _validate(data, path: Path) -> dict:
    if (not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("team", {}), dict)
            or not isinstance(data.get("options", {}), dict)):
        raise EnsembleError(msg("settings_shape", path))
    team = data.setdefault("team", {})
    for role, row in team.items():
        if role not in TEAM_ROLES or not isinstance(row, dict) or any(
                key not in TEAM_FIELDS or not isinstance(value, str) or not value.strip()
                for key, value in row.items()):
            raise EnsembleError(msg("settings_entry", path, role))
    return data


def read(path: Path) -> dict | None:
    """The file's content, or None when it does not exist."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as err:
        raise EnsembleError(msg("settings_read", path, err)) from err
    try:
        data = json.loads(raw)
    except ValueError as err:
        raise EnsembleError(msg("settings_read", path, err)) from err
    return _validate(data, path)


@contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.parent / ".settings.lock", "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _write(path: Path, data: dict) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def layer_path(e: Ensemble | None, layer: str) -> Path:
    if layer == DEFAULT:
        return defaults_path()
    if e is None:
        raise EnsembleError(msg("settings_no_ensemble"))
    return ensemble_path(e)


def team(e: Ensemble | None) -> dict:
    """Each role's row with the layer each value comes from: {role: {field: (value, layer)}}.

    The ensemble's own file wins as a whole when it exists; otherwise the defaults apply.
    """
    if e is not None and (own := read(ensemble_path(e))) is not None:
        source, data = ENSEMBLE, own
    else:
        source, data = DEFAULT, read(defaults_path()) or empty()
    return {role: {field: (value, source) for field, value in row.items()}
            for role, row in data["team"].items()}


def parse_key(key: str) -> tuple[str, str | None]:
    """``team.<role>`` or ``team.<role>.<field>``. Options (``option.<name>``) are handled by the callers."""
    parts = key.split(".")
    if (len(parts) not in (2, 3) or parts[0] != "team" or parts[1] not in TEAM_ROLES
            or (len(parts) == 3 and parts[2] not in TEAM_FIELDS)):
        raise EnsembleError(msg("settings_key", key, ", ".join(TEAM_ROLES), ", ".join(TEAM_FIELDS)))
    return parts[1], parts[2] if len(parts) == 3 else None


def _layer_data(e: Ensemble | None, layer: str) -> dict:
    """What a write to this layer starts from: the file, else (for an ensemble) the defaults it inherits."""
    path = layer_path(e, layer)
    data = read(path)
    if data is None:
        data = read(defaults_path()) if layer == ENSEMBLE else None
    return data or empty()


def _check_effort_in_name(role: str, row: dict, field: str, value: str) -> None:
    """A model name that already carries a thinking level (agy) cannot sit next to an effort: ens add refuses that pair."""
    from . import modellist

    agent = value if field == "agent" else row.get("agent")
    if field == "agent":
        return  # model and effort of the old program are dropped by the caller
    model, effort = (value, row.get("effort")) if field == "model" else (row.get("model"), value)
    if agent and effort and modellist.has_effort(agent, model):
        raise EnsembleError(msg("settings_model_effort", agent, model, effort, role))


def set_value(e: Ensemble | None, layer: str, key: str, value: str) -> tuple[str | None, str]:
    """Set one field. Returns (old value, new value)."""
    role, field = parse_key(key)
    if field is None:
        raise EnsembleError(msg("settings_key", key, ", ".join(TEAM_ROLES), ", ".join(TEAM_FIELDS)))
    value = value.strip()
    if not value:
        raise EnsembleError(msg("settings_empty_value", key))
    path = layer_path(e, layer)
    with _locked(path):
        data = _layer_data(e, layer)
        row = data["team"].setdefault(role, {})
        old = row.get(field)
        if field == "agent" and old is not None and old != value:
            # A model or effort chosen for another program does not carry over.
            row.pop("model", None)
            row.pop("effort", None)
        _check_effort_in_name(role, row, field, value)
        row[field] = value
        _write(path, data)
    return old, value


def reset(e: Ensemble | None, layer: str, key: str) -> bool:
    """Remove one field or a whole role row. In an ensemble the row goes back to the defaults' row."""
    role, field = parse_key(key)
    path = layer_path(e, layer)
    with _locked(path):
        data = _layer_data(e, layer)
        row = data["team"].get(role, {})
        if layer == ENSEMBLE:
            fallback = (read(defaults_path()) or empty())["team"].get(role, {})
        else:
            fallback = {}
        before = dict(row)
        if field is None or field == "agent":
            # Resetting the program resets the whole row: a model belongs to its program.
            row = dict(fallback)
        elif field in fallback and row.get("agent") == fallback.get("agent"):
            row[field] = fallback[field]
        else:
            row.pop(field, None)
        if row:
            data["team"][role] = row
        else:
            data["team"].pop(role, None)
        _write(path, data)
    return before != row


def start(e: Ensemble) -> None:
    """When an ensemble starts: copy the defaults into its own file, so later changes to the defaults
    do not change it. Settings that live in ensemble.json are not copied: ens new already used them."""
    path = ensemble_path(e)
    with _locked(path):
        if read(path) is None:
            data = read(defaults_path()) or empty()
            data["options"] = {k: v for k, v in data.get("options", {}).items() if k not in META}
            _write(path, data)


START_FIELDS = ("agent", "model", "effort", "team")
# The team picker on the start screen: the role table in the settings, or every member on the conductor's program.
START_TEAMS = ("default", "conductor")


def last_start() -> dict:
    """What the start screen's pickers show first: the choice made when an ensemble was last started from it,
    else the conductor row of the defaults, else claude with the default team."""
    data = read(defaults_path()) or {}
    saved = data.get("start") if isinstance(data.get("start"), dict) else {}
    out = {k: v for k, v in saved.items() if k in START_FIELDS and isinstance(v, str) and v.strip()}
    if "agent" not in out:
        out.pop("model", None)
        out.pop("effort", None)
        out.update({field: value for field, (value, _source) in team(None).get(CONDUCTOR, {}).items()})
    out.setdefault("agent", "claude")
    if out.get("team") not in START_TEAMS:
        out["team"] = "default"
    return out


def remember_start(choice: dict) -> None:
    """Keep this start's choice in the defaults file, so the start screen offers it next time."""
    path = defaults_path()
    with _locked(path):
        data = read(path) or empty()
        data["start"] = {k: v for k, v in choice.items() if k in START_FIELDS and v}
        _write(path, data)


def use_conductor_program(e: Ensemble, agent: str, model: str | None, effort: str | None) -> None:
    """The start screen's team "all on the conductor's program": every member role of this ensemble
    uses the conductor's program, model and effort. Only this ensemble's file changes."""
    path = ensemble_path(e)
    row = {k: v for k, v in (("agent", agent), ("model", model), ("effort", effort)) if v}
    with _locked(path):
        data = read(path) or empty()
        for role in roles.ROLES:
            data["team"][role] = dict(row)
        _write(path, data)


def save_as_default(e: Ensemble) -> dict:
    """Copy this ensemble's team into the defaults for new ensembles."""
    own = read(ensemble_path(e))
    if own is None:
        raise EnsembleError(msg("settings_nothing_to_save"))
    path = defaults_path()
    with _locked(path):
        data = read(path) or empty()
        data["team"] = own["team"]
        data.setdefault("options", {}).update(own.get("options", {}))
        meta = e.meta()
        for name in META:
            if meta.get(name) is not None:
                data["options"][name] = meta[name]
        _write(path, data)
    return data


def member_choice(e: Ensemble | None, role: str | None, agent: str | None, model: str | None,
                  effort: str | None) -> dict:
    """Decide the program, model and effort for a member that is being added.

    Order for each value: what the conductor passed; the role's row in the settings (model and effort
    only while the program is the row's program); for the program only, the conductor's own program;
    then (in ops.add_member) the built-in role table in roles.py; then the program's own default. Returns {agent, model, effort, setting, differs}; ``setting`` is the row used, and
    ``differs`` names the values that differ from it because the conductor chose otherwise.
    """
    row = {field: value for field, (value, _source) in team(e).get(role, {}).items()} if role else {}
    if agent is None:
        agent = row.get("agent")
    if agent is None and e is not None:
        # With no setting for the role, a member uses the conductor's program.
        program = _PRESET_APPS.get(e.members().get(CONDUCTOR, {}).get("conductor_program"))
        if program in agents.PRESETS:
            agent = program
    if agent is None:
        raise EnsembleError(msg("settings_no_agent", role) if role else msg("settings_no_role"))
    same_program = row.get("agent", agent) == agent
    chosen_model = model if model is not None else (row.get("model") if same_program else None)
    chosen_effort = effort if effort is not None else (row.get("effort") if same_program else None)
    differs = []
    if row:
        if row.get("agent") and agent != row["agent"]:
            differs.append("agent")
        elif model is not None and row.get("model") and model != row["model"]:
            differs.append("model")
        if same_program and effort is not None and row.get("effort") and effort != row["effort"]:
            differs.append("effort")
    return {"agent": agent, "model": chosen_model, "effort": chosen_effort, "setting": row, "differs": differs}


# Options: thresholds and switches -------------------------------------------------------------
#
# name: (environment variable that still overrides it, built-in value, kind). Kinds: seconds, count,
# percent (a number above zero), bool. The scribe's numbers used to be environment variables only.
OPTIONS = {
    "stall_after": ("ENSEMBLE_STALL_AFTER", 180.0, "seconds"),
    "stopped_after": ("ENSEMBLE_STOPPED_AFTER", 180.0, "seconds"),
    "stopped_report_after": ("ENSEMBLE_STOPPED_REPORT_AFTER", 300.0, "seconds"),
    "conductor_work_after": ("ENSEMBLE_CONDUCTOR_WORK_AFTER", 600.0, "seconds"),
    # How many reads or searches of project files the conductor may make between two ens commands before the
    # scribe tells it to give the question to a member (conductor_reads.py says how 6 was chosen).
    "conductor_research_reads": ("ENSEMBLE_CONDUCTOR_RESEARCH_READS", 6, "count"),
    "user_question_after": ("ENSEMBLE_USER_QUESTION_AFTER", 7200.0, "seconds"),
    "user_question_posts": ("ENSEMBLE_USER_QUESTION_POSTS", 100, "count"),
    "user_question_tasks": ("ENSEMBLE_USER_QUESTION_TASKS", 10, "count"),
    "fast_accept_seconds": ("ENSEMBLE_FAST_ACCEPT_SECONDS", 120.0, "seconds"),
    "fast_accept_statement": (None, True, "bool"),
    "member_limit": (None, 5, "count"),
    # The conductor's own context lines, in percent of its window. Until a person sets them the scribe uses
    # its built-in values per program (first line 60%, hard line 85%, for claude 70%: context.conductor_lines).
    "shift_line": (None, 60, "percent"),
    "shift_hard_line": (None, 85, "percent"),
    # At the hard line the scribe changes the conductor's shift by itself (autoshift.py, which says why it is
    # on by default).
    "auto_shift": (None, True, "bool"),
}
# Settings of one ensemble that live in its ensemble.json. In the defaults file they are what
# `ens new` uses when its own options do not say.
META = {"trust_workspace": "bool", "lang": "lang", "check": "text"}
# Options whose change alters what the conductor should do: a person changing one gets a scribe line.
CONDUCTOR_FACING = {"fast_accept_statement", "member_limit", "trust_workspace", "lang", "check", "auto_shift"}
_TRUE, _FALSE = {"true", "on", "yes", "1"}, {"false", "off", "no", "0"}
_cache: dict[Path, tuple[float, dict | None]] = {}


def _cached(path: Path) -> dict | None:
    """read() for options asked on every scribe cycle: only reread a file when it changed."""
    try:
        stamp = path.stat().st_mtime_ns
    except FileNotFoundError:
        _cache.pop(path, None)
        return None
    hit = _cache.get(path)
    if hit and hit[0] == stamp:
        return hit[1]
    data = read(path)
    _cache[path] = (stamp, data)
    return data


def _parse(name: str, kind: str, raw) -> object:
    if kind == "bool":
        if isinstance(raw, bool):
            return raw
        text = str(raw).strip().lower()
        if text in _TRUE or text in _FALSE:
            return text in _TRUE
    elif kind == "lang":
        if str(raw) in ("zh", "en"):
            return str(raw)
    elif kind == "text":
        return str(raw)
    else:
        try:
            number = float(raw)
        except (TypeError, ValueError):
            number = -1
        # 秒数可以是 0（例如快速验收的界限设成 0 就是不再要求理由），和这些环境变量以前的用法一致
        if (number >= 0 if kind == "seconds" else number > 0) and (kind != "percent" or number < 100):
            return int(number) if kind in ("count", "percent") else number
    raise EnsembleError(msg("settings_bad_value", name, raw, msg(f"settings_kind_{kind}")))


def _kind(name: str) -> str:
    if name in OPTIONS:
        return OPTIONS[name][2]
    if name in META:
        return META[name]
    raise EnsembleError(msg("settings_key", f"option.{name}", ", ".join(TEAM_ROLES), ", ".join(TEAM_FIELDS)))


def option_source(e: Ensemble | None, name: str) -> tuple[object, str]:
    """(value, where it came from): env, ensemble, default or builtin."""
    kind = _kind(name)
    env = OPTIONS.get(name, (None,))[0]
    if env and os.environ.get(env, "").strip():
        try:
            return _parse(name, kind, os.environ[env]), "env"
        except EnsembleError:
            pass  # a broken environment variable falls back to the files, as before
    if name in META and e is not None:
        meta = e.meta()
        if name in meta and meta[name] is not None:
            return meta[name], ENSEMBLE
    for layer, path in ((ENSEMBLE, ensemble_path(e) if e is not None else None), (DEFAULT, defaults_path())):
        if path is None or (name in META and layer == ENSEMBLE):
            continue
        data = _cached(path)
        value = (data or {}).get("options", {}).get(name)
        if value is not None:
            try:
                return _parse(name, kind, value), layer
            except EnsembleError:
                continue
    if name in META:
        return {"trust_workspace": True, "lang": None, "check": None}[name], "builtin"
    return OPTIONS[name][1], "builtin"


def option(e: Ensemble | None, name: str):
    return option_source(e, name)[0]


def set_option(e: Ensemble | None, layer: str, name: str, raw: str) -> tuple[object, object]:
    """Set one option in a layer. Returns (old value, new value)."""
    kind = _kind(name)
    value = _parse(name, kind, raw)
    if name in META and layer == ENSEMBLE:
        if e is None:
            raise EnsembleError(msg("settings_no_ensemble"))
        with e.lock():
            meta = e.meta()
            old = meta.get(name)
            meta[name] = value
            e.save_meta(meta)
        return old, value
    path = layer_path(e, layer)
    with _locked(path):
        data = _layer_data(e, layer)
        options = data.setdefault("options", {})
        old = options.get(name)
        options[name] = value
        _write(path, data)
    return old, value


def reset_option(e: Ensemble | None, layer: str, name: str) -> bool:
    """Remove an option from a layer, so the next layer (defaults, then built-in) applies again.
    For an ensemble's ensemble.json settings the default for new ensembles is written back."""
    _kind(name)
    if name in META and layer == ENSEMBLE:
        if e is None:
            raise EnsembleError(msg("settings_no_ensemble"))
        fallback = (read(defaults_path()) or {}).get("options", {}).get(name)
        if fallback is None:
            fallback = {"trust_workspace": True, "lang": None, "check": None}[name]
            if name == "lang":
                fallback = e.meta().get("lang")  # an ensemble always has a language
        with e.lock():
            meta = e.meta()
            changed = meta.get(name) != fallback
            meta[name] = fallback
            e.save_meta(meta)
        return changed
    path = layer_path(e, layer)
    with _locked(path):
        data = _layer_data(e, layer)
        changed = name in data.get("options", {})
        data.get("options", {}).pop(name, None)
        _write(path, data)
    return changed
