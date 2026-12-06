"""Configuration loading with explicit precedence.

Precedence (low -> high):
  1. built-in defaults (DEFAULTS below)
  2. profile overrides   (assets/profiles.toml [profile.<name>.config])
  3. project file        (docreview.toml)
  4. CLI arguments

The merged result is saved as ``config.effective.json`` together with the
origin of every key so that a reviewer can see why a value is in effect.
"""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path
from typing import Any

from .util import ASSETS_DIR, DocReviewError, canonical_json, sha256_text

SEVERITIES = ["P1", "P2", "P3", "P4"]
AXES = ["TXT", "TERM", "SENT", "PARA", "STRUCT", "TECH", "EVID", "FIG", "COMPLETE", "REV"]

DEFAULTS: dict[str, Any] = {
    "schema_version": 1,
    "language": "ja",
    "profile": "generic",
    "include": ["**/*.md"],
    "exclude": [],
    "output_dir": ".docreview",
    "style": {
        "voice": "preserve",  # desu-masu / dearu / preserve
        "list_voice": "independent",  # independent: bullets may use another voice / same: check bullets too
        "term_policy": "",  # project glossary path (relative to config file)
        "use_builtin_glossary": True,
        "max_sentence_chars": 150,  # 0 disables TXT-004
        "protect_blockquotes": True,
    },
    "lint": {
        "disable": [],  # check ids, e.g. "SENT-004/demonstrative-start"
        "strict": False,
    },
    "review": {
        "max_blocks": 40,
        "split_level": 2,
        "context_blocks": 2,
        "document_level": True,
    },
    "gate": {
        "require_full_coverage": True,
        "fail_on": ["P1", "P2"],
        "require_evidence_for_high_risk": True,
        "require_revision_verification": True,
        "lint_violations_fail": True,
    },
    "evidence": {
        "source_roots": [],
        "allow_network": False,
    },
    "companions": {
        "yomiyasu": "auto",  # auto: use it when installed next to this skill / on: required / off
        "yomiyasu_doc_type": "",  # yomiyasu --doc-type; "" = derived from the profile
        "yomiyasu_allow": [],  # words never imported as companion candidates (besides glossary terms)
        "textlint": "auto",  # auto: use the project's node_modules/.bin/textlint + .textlintrc / on / off
    },
    "exception": [],
}

PROFILES_FILE = ASSETS_DIR / "profiles.toml"


def load_profiles() -> dict[str, Any]:
    with PROFILES_FILE.open("rb") as f:
        return tomllib.load(f).get("profile", {})


def _merge(base: dict, override: dict, origin: dict, label: str, prefix: str = "") -> None:
    for k, v in override.items():
        key = f"{prefix}{k}"
        if k not in base and prefix == "" and k not in DEFAULTS:
            raise DocReviewError(f"unknown configuration key: {key}")
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            for sub in v:
                if sub not in DEFAULTS.get(k, {}):
                    raise DocReviewError(f"unknown configuration key: {key}.{sub}")
            _merge(base[k], v, origin, label, prefix=f"{key}.")
        else:
            base[k] = copy.deepcopy(v)
            origin[key] = label


def _validate(cfg: dict) -> None:
    if cfg["schema_version"] != 1:
        raise DocReviewError(f"unsupported schema_version: {cfg['schema_version']}")
    if cfg["style"]["voice"] not in ("desu-masu", "dearu", "preserve"):
        raise DocReviewError("style.voice must be desu-masu, dearu or preserve")
    if cfg["style"].get("list_voice", "independent") not in ("independent", "same"):
        raise DocReviewError("style.list_voice must be independent or same")
    for s in cfg["gate"]["fail_on"]:
        if s not in SEVERITIES:
            raise DocReviewError(f"gate.fail_on: unknown severity {s}")
    # Non-waivable: a project rule must never turn technical errors into a pass.
    if "P1" not in cfg["gate"]["fail_on"]:
        raise DocReviewError("gate.fail_on must include P1 (technical errors are never waivable by configuration)")
    if not isinstance(cfg["include"], list) or not cfg["include"]:
        raise DocReviewError("include must be a non-empty list of globs")
    for key in ("max_blocks", "split_level", "context_blocks"):
        if not isinstance(cfg["review"][key], int) or cfg["review"][key] < (1 if key != "context_blocks" else 0):
            raise DocReviewError(f"review.{key} must be a positive integer")
    profiles = load_profiles()
    if cfg["profile"] not in profiles:
        raise DocReviewError(f"unknown profile {cfg['profile']!r}; known: {', '.join(sorted(profiles))}")
    for ex in cfg["exception"]:
        for req in ("rule_id", "reason"):
            if not ex.get(req):
                raise DocReviewError(f"exception entry requires {req}: {ex}")


def load_config(config_path: Path | None, cli: dict[str, Any] | None = None) -> tuple[dict, dict]:
    """Return (effective config, origin map)."""
    cfg = copy.deepcopy(DEFAULTS)
    origin: dict[str, str] = {}
    project: dict = {}
    if config_path is not None:
        try:
            with config_path.open("rb") as f:
                project = tomllib.load(f)
        except FileNotFoundError:
            raise DocReviewError(f"config not found: {config_path}")
        except tomllib.TOMLDecodeError as e:
            raise DocReviewError(f"invalid TOML in {config_path}: {e}")
    profile_name = (cli or {}).get("profile") or project.get("profile") or cfg["profile"]
    profiles = load_profiles()
    if profile_name not in profiles:
        raise DocReviewError(f"unknown profile {profile_name!r}; known: {', '.join(sorted(profiles))}")
    _merge(cfg, profiles[profile_name].get("config", {}), origin, f"profile:{profile_name}")
    _merge(cfg, project, origin, f"file:{config_path}" if config_path else "file")
    for k, v in (cli or {}).items():
        if v is None:
            continue
        node = cfg
        parts = k.split(".")
        for p in parts[:-1]:
            node = node[p]
        node[parts[-1]] = v
        origin[k] = "cli"
    _validate(cfg)
    cfg["_config_dir"] = str(config_path.parent.resolve()) if config_path else None
    return cfg, origin


def config_hash(cfg: dict) -> str:
    return sha256_text(canonical_json({k: v for k, v in cfg.items() if not k.startswith("_")}))


def resolve_relative(cfg: dict, value: str, root: Path) -> Path:
    base = Path(cfg["_config_dir"]) if cfg.get("_config_dir") else root
    p = Path(value)
    return p if p.is_absolute() else (base / p)
