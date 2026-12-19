"""Configuration loading: pipeline.toml + the state reference table."""
from __future__ import annotations

import csv
import hashlib
import re
import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "pipeline.toml"
STATES_CSV = PROJECT_ROOT / "config" / "states.csv"


def normalise_name(name: str) -> str:
    """Lower-case and drop everything that is not a letter, so 'J&K(UT) & Ladakh(UT)' -> 'jkutladakhut'."""
    return re.sub(r"[^a-z]", "", str(name).lower())


@dataclass(frozen=True)
class State:
    code: str
    name: str
    region: str


@dataclass
class Config:
    states: list[str]
    start_date: date
    end_date: date
    landing: Path
    warehouse: Path
    bronze_store: Path
    outputs: Path
    daily_priority: list[str]
    monthly_reference: str
    dq: dict
    config_hash: str
    state_ref: dict[str, State] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)
    non_state_labels: list[str] = field(default_factory=list)

    def is_non_state(self, raw_name: str) -> bool:
        n = normalise_name(raw_name)
        return any(normalise_name(x) in n for x in self.non_state_labels)

    def state_code_for(self, raw_name: str) -> str | None:
        """Map a source's state label to our state code, or None for non-state rows (e.g. bulk consumers)."""
        return self.aliases.get(normalise_name(raw_name))

    @property
    def scope_days(self) -> list[date]:
        from datetime import timedelta

        n = (self.end_date - self.start_date).days + 1
        return [self.start_date + timedelta(days=i) for i in range(n)]


def _resolve(p: str, base: Path) -> Path:
    path = Path(p)
    return path if path.is_absolute() else (base / path)


def load_states(path: Path = STATES_CSV) -> tuple[dict[str, State], dict[str, str]]:
    states: dict[str, State] = {}
    aliases: dict[str, str] = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            code = row["state_code"].strip()
            states[code] = State(code, row["state_name"].strip(), row["region"].strip())
            aliases[normalise_name(row["state_name"])] = code
            for alias in row["aliases"].split("|"):
                if alias.strip():
                    aliases[normalise_name(alias)] = code
    return states, aliases


def load_config(path: Path | str | None = None, overrides: dict | None = None) -> Config:
    """Load pipeline.toml. `overrides` replaces [paths] entries (used by the demo and tests)."""
    path = Path(path) if path else DEFAULT_CONFIG
    raw_bytes = path.read_bytes()
    raw = tomllib.loads(raw_bytes.decode("utf-8"))
    paths = dict(raw["paths"])
    paths.update(overrides or {})
    states, aliases = load_states()

    scope = raw["scope"]
    unknown = [s for s in scope["states"] if s not in states]
    if unknown:
        raise ValueError(f"Unknown state codes in config: {unknown}. See config/states.csv")

    # The hash covers only settings that change what gold should contain.
    hash_input = repr((scope, raw["sources"], raw["dq"])).encode()
    return Config(
        states=list(scope["states"]),
        start_date=date.fromisoformat(scope["start_date"]),
        end_date=date.fromisoformat(scope["end_date"]),
        landing=_resolve(paths["landing"], PROJECT_ROOT),
        warehouse=_resolve(paths["warehouse"], PROJECT_ROOT),
        bronze_store=_resolve(paths["bronze_store"], PROJECT_ROOT),
        outputs=_resolve(paths["outputs"], PROJECT_ROOT),
        daily_priority=list(raw["sources"]["daily_priority"]),
        monthly_reference=raw["sources"]["monthly_reference"],
        dq=dict(raw["dq"]),
        config_hash=hashlib.sha256(hash_input).hexdigest()[:16],
        state_ref=states,
        aliases=aliases,
        non_state_labels=list(raw["sources"].get("non_state_labels", [])),
    )
