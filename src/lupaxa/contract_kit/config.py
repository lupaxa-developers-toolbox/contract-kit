"""Configuration sources and precedence.

Precedence, from highest to lowest:

1. The active ``enforcement`` context (invocation, task, or thread).
2. A contract's own mandatory flag. A disabled profile does not skip it.
3. The ``CONTRACTKIT_PROFILE`` environment variable.
4. ``[tool.contractkit]`` in ``pyproject.toml``, when that file is present.
5. The built-in ``full`` profile.

Unknown keys in strict mode raise ``ConfigurationError``. The default strictness
is warn: unknown keys are returned in ``effective_configuration`` and are not
applied. ContractKit does not replace application security checks.
"""

from __future__ import annotations

import os
import tomllib
import warnings
from pathlib import Path

from lupaxa.contract_kit.errors import ConfigurationError

_KNOWN = frozenset({"profile", "strict", "implicit_truth", "statistics", "coverage", "max_repr", "max_capture", "max_violations", "max_report", "redact_names", "redact_paths"})
_CONFIG_PATH: Path | None = None


def set_config_path(path: str | Path | None) -> None:
    """Use this TOML file instead of walking parents for ``pyproject.toml``."""
    global _CONFIG_PATH
    _CONFIG_PATH = Path(path) if path else None


def config_path() -> Path | None:
    """Return the explicit config path, from the API or ``CONTRACTKIT_CONFIG``."""
    if _CONFIG_PATH is not None:
        return _CONFIG_PATH
    env = os.environ.get("CONTRACTKIT_CONFIG", "").strip()
    return Path(env) if env else None


def environment_profile() -> str:
    """Return the profile named by the environment, or ``full``."""
    return os.environ.get("CONTRACTKIT_PROFILE", "").strip() or "full"


def read_pyproject(start: Path | None = None) -> dict[str, object]:
    """Read ``[tool.contractkit]`` from the explicit file, or by walking parents."""
    explicit = config_path()
    if explicit is not None:
        return _read_toml(explicit)
    current = (start or Path.cwd()).resolve()
    for directory in (current, *current.parents):
        candidate = directory / "pyproject.toml"
        if not candidate.is_file():
            continue
        return _read_toml(candidate)
    return {}


def _read_toml(candidate: Path) -> dict[str, object]:
    if not candidate.is_file():
        raise ConfigurationError(f"ContractKit config file does not exist: {candidate}")
    with candidate.open("rb") as handle:
        data = tomllib.load(handle)
    section = data.get("tool", {}).get("contractkit", None) if isinstance(data.get("tool"), dict) else None
    if section is None and isinstance(data, dict) and set(data) <= _KNOWN:
        section = data
    if section is None:
        section = {}
    if not isinstance(section, dict):
        raise ConfigurationError("tool.contractkit must be a table.")
    return _validate(section, source=str(candidate))


def _validate(section: dict[str, object], *, source: str) -> dict[str, object]:
    unknown = sorted(set(section) - _KNOWN)
    strict = str(section.get("strict", "warn"))
    if unknown and strict == "error":
        raise ConfigurationError(f"Unknown contractkit options in {source}: {', '.join(unknown)}.")
    if unknown and strict == "warn":
        warnings.warn(f"Unknown contractkit options in {source}: {', '.join(unknown)}.", stacklevel=2)
    return dict(section)


def file_profile() -> str:
    """Return the profile from pyproject, or an empty string when unset."""
    value = read_pyproject().get("profile", "")
    return str(value) if value else ""


def configured_profile_name() -> str:
    """Environment wins over pyproject. An empty environment still counts as unset."""
    if os.environ.get("CONTRACTKIT_PROFILE", "").strip():
        return environment_profile()
    return file_profile() or "full"
