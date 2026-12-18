"""The only transport for confirmed travel. Recipient determined strictly from current Air identity."""

from travel import *
import subprocess, fcntl, sys, shutil

BIN = Path.home() / ".local/bin/lark-cli"


def lark(*args):
    p = subprocess.run(
        [str(BIN), *args, "--format", "json"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=18,
    )
    if p.returncode:
        raise RuntimeError("lark_exit_" + str(p.returncode))
    x = json.loads(p.stdout)
    if not x.get("ok"):
        raise RuntimeError("lark_not_ok")
    return x["data"]


def identity(pin=""):
    p = subprocess.run(
        [str(BIN), "auth", "status", "--json"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=12,
        check=True,
    )
    a = json.loads(p.stdout)
    u = a["identities"]["user"]["openId"]
    if not a["identities"]["bot"]["available"] or not re.fullmatch(r"ou_[a-zA-Z0-9_-]+", u):
        raise ValueError("no_bot_or_owner")
    selfinfo = lark("contact", "+get-user", "--as", "user")["user"]
    if (
        selfinfo.get("open_id") != u
        or not selfinfo.get("tenant_key")
        or not selfinfo.get("union_id")
    ):
        raise ValueError("owner_unverified")
    fingerprint = H("|".join([a["appId"], selfinfo["tenant_key"], u, selfinfo["union_id"]]))
    if pin and fingerprint != pin:
        raise ValueError("owner_changed")
    return u, fingerprint


def config():
    f = STATE / "config.json"
    if not f.exists() or f.is_symlink() or f.stat().st_mode & 0o077:
        raise ValueError("unsafe_config")
    z = load(f)
    if not re.fullmatch("[a-f0-9]{64}", z["air_fp"]):
        raise ValueError("missing_pin")
    return z


def locally_paused(c):
    return (
        (STATE / "PAUSE").exists()
        or (CONTEXT_ROOT / "PAUSE").exists()
        or bool(get(c, "pause", False))
    )


def paused(c):
    return locally_paused(c) or bool(get(c, "mini_paused", False))


def body(msg):
    raw = msg.get("content", "")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return raw.strip()
    return raw.get("text", "").strip() if isinstance(raw, dict) else ""


def items(data):
    return data if isinstance(data, list) else data.get("messages", data.get("items", []))


def verify(receipt, text):
    m = receipt.get("message_id", "")
    ch = receipt.get("chat_id", "")
    if not re.fullmatch(r"om_[a-zA-Z0-9_-]+", m) or not re.fullmatch(r"oc_[a-zA-Z0-9_-]+", ch):
        return False

    def matches(row):
        a = row.get("sender") or {}
        return (
            row.get("message_id") == m
            and row.get("chat_id", ch) == ch
            and not row.get("deleted")
            and body(row) == text.strip()
            and (a.get("sender_type") or a.get("type")) in ("app", "bot", "application")
        )

    data = lark("im", "+messages-mget", "--as", "bot", "--message-ids", m, "--no-reactions")
    if any(row.get("chat_id") == ch and matches(row) for row in items(data)):
        return True
    # Some CLI releases omit the conversation id in MGET. Check that exact P2P thread.
    data = lark(
        "im",
        "+chat-messages-list",
        "--as",
        "bot",
        "--chat-id",
        ch,
        "--order",
        "desc",
        "--page-size",
        "10",
        "--no-reactions",
    )
    return any(matches(row) for row in items(data))


def submit(u, k, text):
    return lark(
        "im",
        "+messages-send",
        "--as",
        "bot",
        "--user-id",
        u,
        "--text",
        text,
        "--idempotency-key",
        "jarvis-trv-" + k,
    )


def update(c, k, at, status, receipt="", err=""):
    c.execute(
        "UPDATE reminders SET state=?,changed=?,receipt=?,err=? WHERE k=? AND state=?",
        (status, at, receipt, err, k, "claimed"),
    )


def send_one(c, k, at, user, printer=submit, verifier=verify):
    if paused(c):
        return "paused"
    r = claim(c, k, at)
    if not r:
        return "skipped"
    text = render(r, at)
    if (
        paused(c)
        or not c.execute(
            "SELECT 1 FROM events WHERE id=? AND revision=? AND state='active'",
            (r["id"], r["revision"]),
        ).fetchone()
    ):
        update(c, k, at, "suppressed")
        return "suppressed"
    try:
        res = printer(user, k, text)
        mid = res.get("message_id", "")
        if not re.fullmatch(r"om_[a-zA-Z0-9_-]+", mid):
            raise ValueError("no_receipt")
    except Exception as exc:
        reason = str(exc) if re.fullmatch("lark_exit_[0-9]+", str(exc)) else type(exc).__name__
        update(c, k, at, "unknown", err=reason)
        return "unknown"
    ch = res.get("chat_id") or ""
    with tx(c):
        update(c, k, at, "sent", mid, "readback_pending")
        if re.fullmatch(r"oc_[a-zA-Z0-9_-]+", ch):
            put(c, "bot_chat", ch)
            put(
                c,
                "linked:" + mid,
                dict(event=r["id"], rev=r["revision"], when=at, hash=H(text.strip())),
            )
    try:
        ok = verifier(res, text)
    except Exception:
        ok = False
    c.execute(
        "UPDATE reminders SET err=? WHERE k=? AND state='sent'",
        ("" if ok else "readback_unavailable", k),
    )
    return "verified" if ok else "sent"


def run(dry=False):
    cfg = config()
    c = connect()
    at = now()
    if dry:
        print("armed", cfg.get("armed", False), "paused", paused(c), "due", len(due(c, at)))
        for r in c.execute(
            "select stage,due,until,state from reminders where state='scheduled' order by due limit 8"
        ):
            print(r["stage"], stamp(r["due"]), stamp(r["until"]))
        return
    if cfg.get("armed") is not True:
        return
    expire(c, at)
    put(c, "last_tick", at)
    if paused(c) or not due(c, at):
        return
    u, _ = identity(cfg["air_fp"])
    for row in due(c, now()):
        if paused(c):
            break
        if row["source"].startswith("wx"):
            from travel_sources import scan_channel

            try:
                scan_channel(c, cfg, row["channel"], guard=True)
            except Exception as exc:
                put(c, "guard_failure", dict(at=now(), error=type(exc).__name__))
                continue
        elif row["source"] == "calendar":
            if cfg.get("calendar") is not True:
                continue
            from travel_sources import calendar

            try:
                calendar(c, now(), cfg["air_fp"])
            except Exception as exc:
                put(c, "calendar_failure", dict(at=now(), error=type(exc).__name__))
                continue
        if get(c, "bot_chat"):
            from travel_sources import read_feedback

            try:
                read_feedback(c, cfg, now())
            except Exception as exc:
                put(c, "feedback_failure", dict(at=now(), error=type(exc).__name__))
                continue
        with lock("emit"):
            if paused(c):
                break
            send_one(c, row["k"], now(), u)


@contextlib.contextmanager
def lock(name):
    with (STATE / (name + ".lock")).open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


if __name__ == "__main__":
    os.umask(0o077)
    try:
        if sys.argv[1:] not in ([], ["--dry-run"], ["--send"]):
            raise SystemExit(64)
        with lock("dispatch"):
            run(sys.argv[1:] != ["--send"])
    except Exception as exc:
        write(STATE / "dispatcher_error.json", dict(at=now(), error=type(exc).__name__))
        raise SystemExit(1)
