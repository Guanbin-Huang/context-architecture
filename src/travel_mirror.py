"""Air produces a small, private snapshot. Mini receives it but never sends it."""

from travel import *
import sys, subprocess, fcntl


def snapshot(c, t):
    data = []
    for e in c.execute(
        "SELECT * FROM events WHERE kind!='check' AND depart>? ORDER BY depart DESC LIMIT 120",
        (t - 14 * 86400,),
    ):
        r = {
            k: e[k]
            for k in (
                "id",
                "kind",
                "code",
                "origin",
                "dest",
                "depart",
                "revision",
                "state",
                "source",
                "observed",
                "updated",
            )
        }
        r["reminders"] = [
            {k: a[k] for k in ("k", "rev", "stage", "due", "until", "state", "changed", "err")}
            for a in c.execute("SELECT * FROM reminders WHERE event=? ORDER BY due", (e["id"],))
        ]
        r["feedback"] = [
            dict(q) for q in c.execute("SELECT at,kind FROM feedback WHERE event=?", (e["id"],))
        ]
        data.append(r)
    return dict(owner="air", schema=1, events=data, at=t, paused=bool(get(c, "pause", False)))


def accept(data, path):
    if (
        data.get("schema") != 1
        or data.get("owner") != "air"
        or type(data.get("events")) != list
        or len(data["events"]) > 120
    ):
        raise ValueError("snapshot")
    for ev in data["events"]:
        if not re.fullmatch("[a-f0-9]{28}", ev["id"]) or ev["kind"] not in (
            "rail",
            "flight",
            "appointment",
            "interview",
        ):
            raise ValueError("event")
        if not all(re.fullmatch("[a-f0-9]{30}", m["k"]) for m in ev["reminders"]):
            raise ValueError("key")
    with (path.parent / "travel.lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        old = load(path)
        if old.get("at", 0) > data["at"]:
            return False
        # Air is the only writer. Do not roll a confirmed receipt back to pending.
        sent = {
            m["k"] for e in old.get("events", []) for m in e["reminders"] if m["state"] == "sent"
        }
        if any(
            m["k"] in sent and m["state"] != "sent" for e in data["events"] for m in e["reminders"]
        ):
            raise ValueError("sent_regression")
        write(path, data)
    return True


def sync(c, host, probe=False):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", host):
        raise ValueError("invalid mirror alias")
    at = now()
    pack = {"events": []} if probe else snapshot(c, at)
    cmd = 'cd "$HOME/context-architecture" && python3 -B src/travel_mirror.py ' + (
        "status" if probe else "receive"
    )
    r = subprocess.run(
        [
            "ssh",
            "-T",
            "-oBatchMode=yes",
            "-oConnectTimeout=9",
            "-oStrictHostKeyChecking=yes",
            host,
            cmd,
        ],
        input=b"" if probe else json.dumps(pack).encode(),
        capture_output=True,
        timeout=23,
        check=True,
    )
    ack = json.loads(r.stdout)
    if not ack.get("ok") or ack["n"] != len(pack["events"]) or not ack["no_send"]:
        raise ValueError("mirror_failed")
    put(c, "mini_paused", bool(ack["paused"]))
    if not probe:
        put(c, "mini_sync", at)
    return ack


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["status"]:
        from common import S, ROOT as BASE

        print(
            json.dumps(
                dict(
                    ok=True,
                    no_send=True,
                    n=0,
                    paused=(BASE / "PAUSE").exists() or bool(load(S / "status.json").get("paused")),
                )
            )
        )
    elif sys.argv[1:] == ["receive"]:
        from common import S, ROOT as BASE

        value = json.loads(sys.stdin.buffer.read(512 * 1024))
        ok = accept(value, S / "travel.json")
        print(
            json.dumps(
                dict(
                    ok=ok,
                    no_send=True,
                    n=len(value["events"]),
                    paused=(BASE / "PAUSE").exists() or bool(load(S / "status.json").get("paused")),
                )
            )
        )

    else:
        raise SystemExit(64)
