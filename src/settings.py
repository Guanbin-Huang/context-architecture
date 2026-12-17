"""No data directory in the source tree. Private overrides must be explicit."""

import os, json, re
from pathlib import Path

os.umask(0o077)
PROJECT = Path(__file__).resolve().parents[1]
ROOT = Path(os.getenv("CONTEXT_HOME", "~/.local/share/jarvis-context")).expanduser().resolve()
if ROOT.is_relative_to(PROJECT):
    raise ValueError("Keep CONTEXT_HOME outside the repository")
ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
if ROOT.stat().st_mode & 0o077:
    raise ValueError("Private data directory must be mode 700")
cfg = json.loads((PROJECT / "config.example.json").read_text())
p = ROOT / "config.json"
if p.exists():
    overrides = json.loads(p.read_text())
    for section, values in overrides.items():
        for k, v in values.items():
            if type(v) is not type(cfg[section][k]):
                raise ValueError("Configuration type mismatch")
            cfg[section][k] = v
ARCH = cfg["archive"]
WX = cfg["wechat"]
AI = cfg["assistant"]
for field in ("remote", "fallback"):
    if ARCH[field] and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", ARCH[field]):
        raise ValueError("Use SSH aliases")
if not re.fullmatch(r"(?:/|[a-zA-Z0-9_])[a-zA-Z0-9_./-]*", ARCH["remote_command"]):
    raise ValueError("Invalid remote_command")
if min(n for n in WX.values() if type(n) == int) <= 0 or ARCH["reserve_gib"] < 1:
    raise ValueError("Invalid limits")
if not 0 <= AI["quiet_end"] < AI["quiet_start"] < 24 or min(AI["daily_rounds"], AI["max_push"]) < 1:
    raise ValueError("Invalid schedule")

_snapshot = p.read_bytes() if p.exists() else None


def unchanged():
    if (p.read_bytes() if p.exists() else None) != _snapshot or (ROOT / "PAUSE").exists():
        raise RuntimeError("Configuration changed or paused. Restart the service.")


def store_identity():
    if not ARCH["store_id"] or not WX["account"]:
        raise ValueError("Initialize both roles and match the store_id and account")
    import hashlib

    return hashlib.sha256(json.dumps([ARCH["store_id"], WX["account"]]).encode()).hexdigest()
