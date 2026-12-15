"""Model and effort defaults by program and member role."""
from __future__ import annotations

import json

from .messages import msg
from .store import EnsembleError, state_root

FILE_CHANGING_ROLES = ("build", "hard", "chore")
ROLES = (*FILE_CHANGING_ROLES, "review", "look")
FIELDS = ("model", "effort")

# Codex model descriptions come from its 0.177.4 local model list.
# The team chose medium effort for most roles and low for repetitive work (Q-28).
DEFAULTS = {
    "codex": {
        "build": ("gpt-6.2-sol", "medium"),    # Codex: Fast, go-to model for coding and everyday work.
        "hard": ("gpt-6.3-astra", "medium"),   # Codex: Our most capable and intuitive model.
        "chore": ("gpt-6-luna", "low"),        # Codex: Fast and affordable model for easier tasks.
        "review": ("gpt-6.3-astra", "medium"), # Ensemble: review Sol’s work with a different model.
        "look": ("gpt-6.1-terra", "medium"),   # Codex: Efficient model for visual understanding and computer use.
    },
    "claude": {
        "build": ("sonnet", "medium"),        # Team recommendation: everyday coding.
        "hard": ("opus", "medium"),           # Team recommendation: difficult tasks.
        "chore": ("haiku", "low"),            # Team recommendation: repetitive tasks.
        "review": ("opus", "medium"),         # Team recommendation: review Sonnet’s work with Opus.
        "look": ("sonnet", "medium"),         # Team recommendation: screenshots and interface work.
    },
}


def table() -> dict:
    """Return the effective options, each paired with its source."""
    effective = {
        agent: {role: {key: (value, "role_builtin") for key, value in zip(FIELDS, values)}
                for role, values in entries.items()}
        for agent, entries in DEFAULTS.items()
    }
    path = state_root() / "roles.json"
    try:
        custom = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return effective
    except (OSError, ValueError) as err:
        raise EnsembleError(msg("role_file_error", path, err)) from err
    if not isinstance(custom, dict):
        raise EnsembleError(msg("role_file_shape", path))
    for agent, entries in custom.items():
        if not agent.strip() or not isinstance(entries, dict):
            raise EnsembleError(msg("role_file_shape", path))
        for role, fields in entries.items():
            if (role not in ROLES or not isinstance(fields, dict)
                    or any(key not in FIELDS or not isinstance(value, str) or not value.strip()
                           for key, value in fields.items())):
                raise EnsembleError(msg("role_file_entry", path, agent, role))
            target = effective.setdefault(agent, {}).setdefault(role, {})
            target.update({key: (value, "role_custom") for key, value in fields.items()})
    return effective


def select(agent: str, role: str, model: str | None, effort: str | None) -> tuple[str | None, str | None, dict]:
    defaults = table().get(agent, {}).get(role, {})
    return (model if model is not None else defaults.get("model", (None,))[0],
            effort if effort is not None else defaults.get("effort", (None,))[0], defaults)
