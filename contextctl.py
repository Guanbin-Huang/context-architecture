#!/usr/bin/env python3
"""Jarvis CLI. Explicit imports and on-demand search never invoke the proactive model."""

import argparse, os, sys, json, tempfile, subprocess, contextlib, datetime as dt
import io
from pathlib import Path

os.umask(0o077)
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE / "src"))


def lines(path):
    with Path(path).open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def demo():
    # A new process guarantees even an existing real config cannot affect the demo.
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(
            [sys.executable, "-B", __file__, "demo-local"],
            env=dict(os.environ, CONTEXT_HOME=folder),
            check=True,
        )


def main():
    parser = argparse.ArgumentParser(description="Jarvis • read, archive and trace")
    commands = parser.add_subparsers(dest="cmd", required=True)
    for name in ("demo", "init", "sync", "bounds", "status", "drain", "serve", "tick", "reflect"):
        commands.add_parser(name)
    for name in ("ingest", "signals"):
        commands.add_parser(name).add_argument("path", type=Path)
    item = commands.add_parser("map")
    item.add_argument("path", type=Path)
    item.add_argument("mapping", type=Path)
    session = commands.add_parser("session")
    session.add_argument("path", type=Path)
    session.add_argument("--thread", required=True)
    cmd = commands.add_parser("wechat")
    cmd.add_argument("uid")
    for entry in (cmd, commands.add_parser("recordings")):
        entry.add_argument("--since", required=True)
        entry.add_argument("--until", required=True)
    cmd = commands.add_parser("search")
    cmd.add_argument("question")
    cmd.add_argument("--timeline", action="store_true")
    cmd.add_argument("--since")
    cmd.add_argument("--until")
    cmd.add_argument("--chat")
    cmd.add_argument("-n", type=int, default=5)
    cmd.add_argument("--exact", action="store_true")
    commands.add_parser("open").add_argument("id", type=int)
    commands.add_parser("embed").add_argument("limit", type=int, nargs="?")
    commands.add_parser("receiver").add_argument(
        "op", choices=["import", "lookup", "status", "open", "identity"]
    )
    if sys.argv[1:] == ["demo-local"]:
        import secrets

        example = json.loads((BASE / "config.example.json").read_text())
        example["wechat"]["account"] = "demo-owner"
        example["archive"]["store_id"] = secrets.token_hex(16)
        with (Path(os.environ["CONTEXT_HOME"]) / "config.json").open("x") as f:
            json.dump(example, f)
        import ingest, library

        if (ingest.ROOT / "library.sqlite").exists():
            raise ValueError("Demo requires empty state")
        with contextlib.redirect_stdout(io.StringIO()):
            for _ in range(2):
                ingest.ingest(lines(BASE / "examples/sample.jsonl"), "demo-owner")
                with contextlib.closing(library.connect()) as db:
                    count = library.status(db)["messages"]
                    if _ == 0:
                        first = count
            hits = library.search(library.connect(), "蓝桥评审", 10, True)
        print(
            json.dumps(
                dict(
                    matches=len(hits),
                    verified=all(h["refs"] for h in hits) and count == 5,
                    added_on_replay=count - first,
                    sources=sorted(h["title"] for h in hits),
                ),
                ensure_ascii=False,
            )
        )
        return
    a = parser.parse_args()
    if a.cmd == "demo":
        return demo()
    from settings import AI, ARCH, WX, ROOT
    import sync, library, ingest

    if a.cmd == "init":
        with (ROOT / "config.json").open("x") as f:
            import secrets

            cfg = json.loads((BASE / "config.example.json").read_text())
            cfg["archive"]["store_id"] = secrets.token_hex(16)
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        print(ROOT / "config.json")
        return
    if a.cmd in ("receiver", "embed"):
        if a.cmd == "receiver":
            if a.op == "identity":
                from settings import store_identity, unchanged

                unchanged()
                print(store_identity())
                return
            sys.argv = [__file__, a.op]
        else:
            n = a.limit or ARCH["embedding_batch"]
            if not 1 <= n <= 10000:
                raise ValueError("Bad batch size")
            sys.argv = [__file__, "embed", str(n)]
        return library.main()
    if a.cmd == "search":
        payload = vars(a).copy()
        payload.pop("cmd")
        print(sync.remote("lookup", sync.encode(payload)).decode().strip())
        return
    if a.cmd == "open":
        print(sync.remote("open", str(a.id).encode()).decode().strip())
        return
    if a.cmd == "status":
        stats = json.loads(sync.remote("status", b""))
        if (ROOT / "state.sqlite").exists():
            c = sync.store()
            stats.update(
                pending_batches=c.execute("select count(*) from batches where synced=0").fetchone()[0],
                reader_errors=c.execute("select count(*) from inventory where err!=''").fetchone()[0],
                last_check=sync.get(c, "increment_checked"),
                tables=sync.get(c, "catalog_count"),
                unknown_tables=sync.get(c, "unresolved_tables"),
            )
        print(json.dumps(stats))
        return
    if a.cmd in ("tick", "reflect", "serve"):
        if not AI["enabled"] or not AI["allow_model"] or not AI["model"]:
            raise ValueError("Enable the assistant and an authorized model explicitly")
        if AI["notify_self"] and not (AI["recipient_digest"] and AI["calendar"]):
            raise ValueError("Requires owner pin and calendar recheck")
        from common import bind_owner

        bind_owner()
        import proactive, reflect

        if a.cmd == "reflect":
            print(reflect.run())
        elif a.cmd == "serve":
            proactive.serve()
        else:
            proactive.tick()
        return
    if (ROOT / "PAUSE").exists():
        return
    if a.cmd == "sync":
        return sync.cycle()
    if a.cmd == "drain":
        return sync.drain(sync.store(), 8)
    if a.cmd == "bounds":
        import bounds

        c = sync.store()
        with sync.exclusive("reader"):
            if not sync.get(c, "full"):
                raise ValueError("Run sync first")
            bounds.measure(c)
        return
    if a.cmd == "signals":
        # Separate, deliberate model input. No access to the message archive.
        from common import put, S, iso, bind_owner

        bind_owner()
        from context import clean

        refs = []
        activity = []
        for item in lines(a.path):
            source = item["source"]
            if source not in ("request", "post", "comment", "meeting", "session", "recording"):
                raise ValueError("Only explicitly curated non-chat inputs are allowed")
            stamp = dt.datetime.fromisoformat(item["at"])
            if not stamp.tzinfo:
                raise ValueError("Timestamp must contain a zone")
            text = clean(item["text"], 180)
            if not text:
                continue
            own = item["mine"] is True
            day = stamp.astimezone(sync.TZ).date().isoformat()
            role = (
                {"request": "request", "post": "own_post", "comment": "own_reply"}.get(
                    source, "reference"
                )
                if own
                else "reference"
            )
            refs.append(
                dict(
                    role=role,
                    source={
                        "request": "本人指令",
                        "post": "抖音",
                        "comment": "抖音",
                        "meeting": "飞书",
                        "session": "会话",
                        "recording": "过往录音",
                    }[source],
                    text=text,
                    day=day,
                )
            )
            if own and source == "post":
                activity.append(
                    dict(
                        at=iso(stamp.astimezone(sync.TZ)),
                        text=text,
                        published=day,
                        new=True,
                        play=item.get("views"),
                        comments=item.get("comments"),
                        previous=item.get("previous"),
                    )
                )
        put(S / "references.json", refs)
        put(S / "activity.json", activity)
        print(json.dumps(dict(references=len(refs), activity=len(activity))))
        return
    with sync.exclusive("reader"):
        if a.cmd in ("map", "session"):
            import sources

            events = (
                sources.mapped(a.path, a.mapping) if a.cmd == "map" else sources.codex(a.path, a.thread)
            )
            result = ingest.ingest(events, WX["account"])
        elif a.cmd == "wechat":
            result = ingest.cli_export(a.uid, a.since, a.until)
        elif a.cmd == "recordings":
            result = ingest.ingest(
                ingest.recordings(AI["transcript_db"], AI["device"], a.since, a.until), WX["account"]
            )
        else:
            result = ingest.ingest(lines(a.path), WX["account"])
    print(json.dumps(result))


if __name__ == "__main__":
    main()
