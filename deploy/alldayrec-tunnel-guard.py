"""Recover only the dedicated, unresponsive AllDayRec reverse forward."""

import os, re, signal, subprocess, sys, time
from pathlib import Path


def health():
    return (
        subprocess.run(
            [
                "/usr/bin/curl",
                "--noproxy",
                "*",
                "-fs",
                "--max-time",
                "4",
                "-o",
                "/dev/null",
                "http://127.0.0.1:18770/api/health",
            ]
        ).returncode
        == 0
    )


def candidate(listeners, sessions):
    targets = [l for l in listeners if "127.0.0.1:18770" in l.split()]
    if len(targets) != 1:
        return
    m = re.search(r'"sshd",pid=(\d+),', targets[0])
    if not m:
        return
    ident = "pid=" + m[1] + ","
    if sum(ident in l for l in listeners) != 1:
        return
    links = [l for l in sessions if ident in l]
    if len(links) != 1:
        return
    timer = re.search(r"timer:\(on,[^,]+,(\d+)\)", links[0])
    if timer and int(timer[1]) >= 3:
        return int(m[1])


def stuck():
    def read(*args):
        return subprocess.check_output(["/usr/bin/ss", *args], text=True, timeout=4).splitlines()

    return candidate(read("-Hlnpt"), read("-Hntop", "state", "established", "( sport = :22 )"))


def run():
    if health():
        return
    pid = stuck()
    if not pid:
        return
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return
    try:
        if Path("/proc/%d/comm" % pid).read_text().strip() != "sshd":
            return
        for _ in range(2):
            time.sleep(6)
            if health() or stuck() != pid:
                return
        signal.pidfd_send_signal(fd, signal.SIGTERM)
        print("Released stale AllDayRec SSH forward", pid, flush=True)
    except (ProcessLookupError, FileNotFoundError):
        return
    finally:
        os.close(fd)


if __name__ == "__main__":
    if sys.argv[1:] in (["--check"], ["--check-host"]):
        listener = 'LISTEN 0 128 127.0.0.1:18770 *:* users:(("sshd",pid=456,fd=5))'
        stale = '0 6200 server:22 remote:1234 users:(("sshd",pid=456,fd=4)) timer:(on,10sec,5)'
        assert candidate([listener], [stale]) == 456
        assert not candidate([listener], [stale.replace("on,", "keepalive,")])
        assert not candidate([listener], [stale.replace("sec,5", "sec,1")])
        assert not candidate([listener, listener.replace("18770", "7777")], [stale])
        assert not candidate([listener.replace("sshd", "other")], [stale])
        assert not candidate([listener], [stale.replace("456", "457")])
        if sys.argv[1:] == ["--check"]:
            print("synthetic isolation checks passed")
            sys.exit(0)
        assert hasattr(signal, "pidfd_send_signal") and hasattr(os, "pidfd_open")
        assert health() and not stuck()
        print("health and isolation checks passed")
    elif sys.argv[1:] == ["--recover"]:
        run()
