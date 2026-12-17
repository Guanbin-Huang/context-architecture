"""Private, local runtime. No recording or model service imports."""

import os, sys, json, fcntl, datetime as dt, time, subprocess, signal, re, hashlib
from pathlib import Path

os.umask(0o077)
HOME = Path.home()
from settings import ROOT, AI

S = ROOT / "state"
S.mkdir(mode=0o700, exist_ok=True)
os.environ.update(
    PATH=f"{HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
    TZ="Asia/Shanghai",
    LANG="en_US.UTF-8",
)
time.tzset()


def now():
    return dt.datetime.now()


def iso(t=None):
    return (t or now()).isoformat(timespec="seconds")


def load(file, default=None):
    path = Path(file)
    if not path.exists():
        return {} if default is None else default
    return json.loads(path.read_text())


def put(path, obj):
    path = Path(path)
    tmp = path.with_name("." + path.name + "." + str(os.getpid()))
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1))
    tmp.replace(path)


def lock(name, wait=False):
    f = (S / (name + ".lock")).open("a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BlockingIOError:
        sys.exit(0)
    return f


def call(argv, timeout=20, body=None, cwd=ROOT):
    with subprocess.Popen(
        argv,
        cwd=cwd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
    ) as p:
        try:
            out, _ = p.communicate(body, timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
            raise TimeoutError(argv[0])
        if p.returncode:
            raise RuntimeError(Path(argv[0]).name + " exit " + str(p.returncode))
        return out


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


OWNER = AI["recipient_digest"]


def owner():
    if not OWNER:
        raise RuntimeError("recipient_changed")
    d = json.loads(call(["lark-cli", "auth", "status", "--json"], 10))
    uid = d["identities"]["user"]["openId"]
    if not uid.startswith("ou_") or digest(uid) != OWNER:
        raise RuntimeError("recipient_changed")
    return uid


def guard_output():
    from settings import unchanged

    unchanged()
    if not AI["enabled"]:
        raise RuntimeError("Assistant disabled")
    pin = load(S / "owner.json")
    if pin.get("recipient") != OWNER:
        raise RuntimeError("Owner not bound")


def bind_owner():
    with lock("identity", True):
        path = S / "owner.json"
        if not path.exists():
            put(path, {"recipient": OWNER})
        if load(path).get("recipient") != OWNER:
            raise RuntimeError("Use separate state for another recipient")
