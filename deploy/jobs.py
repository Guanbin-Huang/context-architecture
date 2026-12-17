"""Install only explicitly named macOS user jobs, never change existing jobs."""

import argparse, os, sys, subprocess, plistlib
from pathlib import Path

os.umask(0o077)
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "src"))
from settings import ROOT, WX, ARCH, AI

parser = argparse.ArgumentParser()
parser.add_argument("task", choices=["sync", "embed", "tick", "reflect"])
parser.add_argument("--install", action="store_true", help="Default is a dry run")
job = parser.parse_args()
if not (ROOT / "config.json").is_file():
    raise SystemExit("Run contextctl.py init and configure this host")
if job.task == "sync" and not (WX["live_directory"] and WX["account"]):
    raise SystemExit("Full live adapter required")
if job.task == "embed" and not Path(ARCH["embedding_model"]).expanduser().is_file():
    raise SystemExit("Model missing")
if job.task in ("tick", "reflect") and not (AI["enabled"] and AI["allow_model"] and AI["model"]):
    raise SystemExit("Assistant disabled")
label = "local.context.jarvis." + job.task
settings = {
    "sync": dict(StartInterval=120),
    "embed": dict(StartInterval=60),
    "tick": dict(KeepAlive=True, ThrottleInterval=30),
    "reflect": dict(StartCalendarInterval=dict(Hour=0, Minute=0)),
}[job.task]
cmd = "serve" if job.task == "tick" else job.task
spec = dict(
    Label=label,
    ProgramArguments=[sys.executable, "-B", str(root / "contextctl.py"), cmd],
    WorkingDirectory=str(ROOT),
    RunAtLoad=True,
    ProcessType="Background",
    Nice=12,
    LowPriorityIO=True,
    EnvironmentVariables={"CONTEXT_HOME": str(ROOT), "TZ": "Asia/Shanghai", "PATH": os.environ["PATH"]},
    StandardErrorPath=str(ROOT / (job.task + ".stderr")),
    **settings,
)
if not job.install:
    print("Preview:", label, settings, "RunAtLoad=True")
    raise SystemExit
if sys.platform != "darwin":
    raise SystemExit("Use a user scheduler on this platform")
path = Path.home() / "Library/LaunchAgents" / (label + ".plist")
if path.exists() and plistlib.loads(path.read_bytes()) != spec:
    raise SystemExit("Existing job differs")
if not path.exists():
    with path.open("xb") as f:
        plistlib.dump(spec, f)
domain = "gui/" + str(os.getuid())


def loaded():
    return (
        subprocess.run(["launchctl", "print", domain + "/" + label], capture_output=True).returncode == 0
    )


if not loaded():
    subprocess.run(["launchctl", "bootstrap", domain, str(path)], check=True)
if not loaded():
    raise SystemExit("Not loaded")
print("Loaded", label)
