"""Build a first-pass, per-table coverage manifest inside wechat-use live.
Only count and time bounds here. Content is always returned by live history."""

import hashlib, re, sys, json, time
import sync as S


def measure(c):
    base = S.get(c, "base")
    anchor = S.now()
    results = {}
    totals = {}
    with S.live(c) as (wx, b, who):
        col = wx.base.ident(b.schema["message"]["create_time"])
        known = {
            "msg_" + hashlib.md5(r["chat"].encode()).hexdigest(): r["id"]
            for r in c.execute("select * from inventory")
        }
        for rel in b.meta()["shards_discovered"]:
            db = b.db(rel)
            names = db.query(
                "select name from sqlite_master where type='table' and name glob 'Msg_*'",
                (),
                max_rows=150000,
            )
            for (name,) in names:
                if not re.fullmatch(r"Msg_[a-fA-F0-9]{32}", name):
                    continue
                uid = known.get(name.lower())
                if not uid:
                    continue
                t = wx.base.ident(name)
                # The metadata gives the order for empty months but never an acknowledgement.
                n, lo, hi = db.query(
                    f"select count(*),min({col}),max({col}) from {t} where {col}<?",
                    (anchor,),
                    max_rows=1,
                )[0]
                bucket = results.setdefault(uid, [])
                bucket.append((rel, n, lo, hi))
            if not b.meta()["databases_read"][rel]["stat_fence_passed"]:
                raise RuntimeError("catalog_fence")
            print("checked", len(results), flush=True)
    c.execute(
        """create table if not exists bounds(id text,shard text,measured int,n int,lo int,hi int,primary key(id,shard))"""
    )
    with c:
        c.executemany(
            "insert or replace into bounds values(?,?,?,?,?,?)",
            [
                (uid, rel, anchor, n, lo, hi)
                for uid, parts in results.items()
                for rel, n, lo, hi in parts
            ],
        )
        for uid, parts in results.items():
            latest = max((int(hi) for _, _, _, hi in parts if hi), default=0)
            if latest <= 0:
                continue
            stage = S.phase(base, latest)
            if stage <= 1:
                continue
            c.execute(
                """update inventory set phase=?,hi=?,observed=?,err='',retry=0
                         where id=? and phase=0 and observed=0 and retry=0""",
                (stage, anchor, anchor, uid),
            )
            if c.execute("select changes()").fetchone()[0]:
                c.execute(
                    "insert or replace into coverage values(?,?,?,?,?)",
                    (uid, 1, S.boundary(base, 1), anchor, 0),
                )
                c.execute("insert or replace into sweep values(?,?)", (uid, anchor))
        S.setval(c, "bounds_at", anchor)
    print(
        "bounds",
        c.execute("select count(distinct id),sum(n),min(lo),max(hi) from bounds").fetchone()[:],
        flush=True,
    )


if __name__ == "__main__":
    c = S.store()
    with (S.ROOT / "reader.lock").open("a") as guard:
        S.fcntl.flock(guard, S.fcntl.LOCK_EX)
        measure(c)
