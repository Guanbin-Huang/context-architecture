"""Synthetic unit and integration tests. No real chat, SSH or model calls."""

import contextlib, datetime as dt, tempfile, unittest, json, gzip, sqlite3
from pathlib import Path
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import sync as A
import library as M


class Live:
    def __init__(self):
        self.calls = []

    def message_sources(self, uid):
        return "", ["one"], []

    def meta(self):
        return dict(shards_discovered=["one"])

    def history(self, uid, limit, start, end, order):
        self.calls.append((start, end))
        return dict(
            rows=[],
            meta=dict(
                live=True,
                talker=uid,
                shards_discovered=["one"],
                shards_searched=["one"],
                truncated=False,
                databases_read={"one": {"stat_fence_passed": True}},
            ),
        )

    def message_key(self, r):
        return (
            ("server", str(r["server_id"])) if r["server_id"] else ("local", "one", str(r["local_id"]))
        )

    def collect_export(self, reader, uid, lo, hi, size):
        return reader(uid, size, lo, hi, "asc")["rows"], [dict(truncated=False)]


BASE = int(dt.datetime(2026, 3, 31, 12, tzinfo=A.TZ).timestamp())


def msg(i=1, text="蓝桥评审准备", ts=BASE - 1, mine=True):
    return dict(
        sender_wxid="owner" if mine else "other",
        sender_display_name="样例",
        local_id=str(i),
        server_id=str(7000 + i),
        create_time=ts,
        created_at=M.timestamp(ts),
        display_text=text,
        local_type=1,
        shard="one",
        sort_seq=i,
    )


class Flow(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(A, "ROOT", self.root))
        self.air = A.store()
        self.stack.callback(self.air.close)
        self.mini = M.connect(True, self.root / "library.sqlite")
        self.stack.callback(self.mini.close)
        self.b = Live()
        self.stack.enter_context(patch.dict(A.ARCH, store_id="testing", remote="", fallback=""))
        self.stack.enter_context(patch.dict(A.WX, account="owner"))
        with self.air:
            A.setval(self.air, "base", BASE)
            A.setval(self.air, "owner", A.sha(b"owner"))
            for who in ("x", "y", "z"):
                self.air.execute(
                    "insert into inventory(id,chat,title,kind,last) values(?,?,?,'person',0)",
                    (A.sha(who.encode()), who, who),
                )

    def ch(self, name="x"):
        return self.air.execute("select * from inventory where chat=?", (name,)).fetchone()

    def make(self, rows, name="x", stage=1, start=None, end=BASE):
        with self.air:
            A.pack(
                self.air,
                self.b,
                self.b,
                "owner",
                self.ch(name),
                stage,
                start or A.boundary(BASE, 1),
                end,
                rows,
                1,
            )
        return self.air.execute("select payload,token from batches order by seq desc limit 1").fetchone()

    def count(self, t="messages"):
        return self.mini.execute("select count(*) from " + t).fetchone()[0]

    def test_months(self):
        self.assertEqual(M.timestamp(A.boundary(BASE, 1))[:10], "2026-02-28")
        for m in (1, 2, 3, 4, 5, 25, 47):
            self.assertEqual(A.phase(BASE, A.boundary(BASE, m)), m)
            self.assertEqual(A.phase(BASE, A.boundary(BASE, m) - 1), m + 1)

    def test_priorities(self):
        p = A.score([msg(), msg(2, mine=False)], "owner", "person")[0]
        self.assertGreater(p, A.score([msg(mine=False)] * 4000, "owner", "group")[0])
        self.assertGreater(
            A.score([msg(), msg(ts=BASE - 86400), msg(mine=False)], "owner", "person")[0], p
        )

    def test_ack_and_overlap(self):
        pair = self.make([msg()])
        M.receive(self.mini, *pair)
        M.receive(self.mini, *pair)
        M.receive(self.mini, *self.make([msg(), msg(2, ts=BASE + 4)], stage=0, end=BASE + 10))
        self.assertEqual((self.count(), self.count("receipts"), self.count("docs")), (2, 2, 1))
        self.assertEqual(self.count("versions"), 0)

    def test_edit_and_late_arrival(self):
        M.receive(self.mini, *self.make([msg()]))
        M.receive(
            self.mini, *self.make([msg(2, "较早的一句话", BASE - 100), msg(text="改过的内容")], stage=0)
        )
        self.assertEqual(self.count("versions"), 1)
        self.assertEqual(M.search(self.mini, "蓝桥评审", 3, True), [])
        h = M.search(self.mini, "改过的内容", 3, True, chat="x")[0]
        self.assertEqual(h["refs"], ["server/7002", "server/7001"])
        self.assertFalse(M.search(self.mini, "改过的内容", 3, True, until=h["day"]))

    def test_collision_scoped(self):
        for name in ["x", "y"]:
            M.receive(self.mini, *self.make([msg()], name))
        self.assertEqual(self.count(), 2)
        self.assertEqual(len(M.search(self.mini, "评审准备", 4, True, "x")), 1)
        self.mini.execute("update chats set title='both'")
        self.mini.commit()
        with self.assertRaises(ValueError):
            M.search(self.mini, "准备", 3, True, "both")

    def test_media_and_text(self):
        media = dict(msg(text="[语音]"), local_type=34, server_id=0)
        M.receive(self.mini, *self.make([media, msg(2, "说明" * 600)]))
        self.assertEqual(self.count(), 2)
        self.assertGreaterEqual(self.count("docs"), 3)
        self.assertEqual(
            self.mini.execute("select length(raw) from messages where k=?", ("local/one/1",)).fetchone()[
                0
            ]
            > 0,
            True,
        )

    def test_invalid_owner(self):
        M.receive(self.mini, *self.make([msg()]))
        A.setval(self.air, "owner", "wrong")
        with self.assertRaises(ValueError):
            M.receive(self.mini, *self.make([msg(2)]))
        self.assertEqual(self.count(), 1)

    def test_missing_shard(self):
        old = self.b.history

        def bad(*args):
            d = old(*args)
            d["meta"]["shards_searched"] = []
            return d

        self.b.history = bad
        with self.assertRaises(RuntimeError):
            A.acquire(self.air, self.b, self.b, "owner", self.ch(), BASE + 10)
        self.assertEqual(self.ch()["observed"], 0)

    def test_short_receipt_no_block(self):
        x = self.make([msg()], "x")
        self.make([msg()], "y")
        z = self.make([msg()], "z")
        with patch.object(A, "remote", side_effect=[A.encode([x[1], 1]), A.encode([z[1], 1])]):
            A.transmit(self.air)
            A.transmit(self.air)
        rows = list(self.air.execute("select synced,payload is null from batches order by seq"))
        self.assertEqual([tuple(r) for r in rows], [(1, 1), (0, 0), (1, 1)])

    def test_reject_changed_receiver(self):
        self.make([msg()])
        with patch.dict(A.ARCH, remote="alternate"), patch.object(A, "remote") as call:
            with self.assertRaises(RuntimeError):
                A.transmit(self.air)
            call.assert_not_called()
        with patch.dict(A.WX, account="different"), patch.object(A, "remote") as call:
            with self.assertRaises(RuntimeError):
                A.transmit(self.air)
            call.assert_not_called()

    def test_disconnect(self):
        self.make([msg()])
        with patch.object(A, "remote", side_effect=RuntimeError("offline")):
            with self.assertRaises(RuntimeError):
                A.transmit(self.air)
        self.assertEqual(self.air.execute("select synced from batches").fetchone()[0], 0)

    def test_damaged_batch_rollback(self):
        blob, token = self.make([msg(), msg(2, ts=BASE + 40)])
        with self.assertRaises(ValueError):
            M.receive(self.mini, blob, "bad")
        with self.assertRaises(ValueError):
            M.receive(self.mini, blob, token)
        self.assertEqual(self.count(), 0)
        self.assertEqual(self.count("receipts"), 0)

    def test_hidden_and_late(self):
        later = BASE + 86400 * 31
        A.acquire(self.air, self.b, self.b, "owner", self.ch(), later)
        self.assertEqual(self.b.calls[0], (A.boundary(BASE, 1), later))
        self.assertEqual(self.ch()["observed"], later)
        self.assertEqual(self.ch()["phase"], -1)

    def test_hidden_rotation_and_overlap(self):
        A.acquire(self.air, self.b, self.b, "owner", self.ch(), BASE)
        self.b.calls.clear()
        with (
            patch.object(A, "live", return_value=contextlib.nullcontext((self.b, self.b, "owner"))),
            patch.object(A, "enumerate_chats"),
            patch.object(A, "now", return_value=BASE + 86405),
        ):
            A.fresh(self.air)
        self.assertEqual(self.b.calls[0], (BASE - 48 * 3600, BASE + 86405))


if __name__ == "__main__":
    unittest.main()
