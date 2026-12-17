import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
"""Local fixtures only. No service, model, archive or live chat access."""
from contextlib import ExitStack
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import common as F, context as X, brain as B, notify as N, proactive as P, cadence as C, reflect as R
from common import dt, iso, load, put, Path
from test_proactive import sample, blank, A

D = dt.timedelta


def rated(op="有用", group="live", card="c", at=A):
    return dict(op=op, group=group, card=card, at=iso(at), id=card + op, topic="培训")


def review():
    return dict(
        review="复核昨天的证据",
        strategy="followup",
        test="只在有本人佐证时核对",
        blindspot="遗漏准备时间",
    )


class Adapt(unittest.TestCase):
    def setUp(self):
        self.ctx = ExitStack()
        self.addCleanup(self.ctx.close)
        self.root = Path(self.ctx.enter_context(TemporaryDirectory()))
        self.state = self.root / "state"
        self.state.mkdir()
        for mod in (F, X, C, R, P, N):
            for name, value in [("ROOT", self.root), ("S", self.state)]:
                if hasattr(mod, name):
                    self.mock(mod, name, new=value)
        self.status = self.state / "status.json"
        self.mock(P, "STATE", new=self.status)
        self.mock(P, "now", return_value=A)
        self.mock(P, "agenda", return_value=dict(read=iso(A), events=[], ok=True))
        self.mock(P, "window", return_value=[])
        self.mock(P, "connections", return_value=[])
        self.mock(P, "decide", side_effect=AssertionError("unexpected reasoning"))
        self.mock(P, "deliver", side_effect=AssertionError("no sends"))
        self.mock(P, "feedback", return_value=[])
        self.mock(R, "window", return_value=[])
        self.mock(R, "ask", return_value=review())
        self.mock(F, "call", side_effect=AssertionError("no real tool calls"))
        self.mock(N, "lark", side_effect=AssertionError("no real chat"))

    def mock(self, *a, **kw):
        return self.ctx.enter_context(patch.object(*a, **kw))

    def test_feedback_bounds_and_decay(self):
        old = rated(at=A - D(days=28))
        self.assertLess(1, C.learn([old], A)["weights"]["live"])
        self.assertLess(C.learn([old], A)["weights"]["live"], C.learn([rated()], A)["weights"]["live"])
        w = C.learn([rated("没用", card=str(i)) for i in range(130)], A)["weights"]
        self.assertLess(w["live"], 0.75)
        self.assertGreaterEqual(w["live"], 0.7)
        self.assertEqual(w["calendar"], 1)
        self.assertEqual(C.learn([], A)["weights"], C.learn([rated("已处理")], A)["weights"])

    def test_timing_separate_and_latest_explicit(self):
        f = [rated(), rated("没用"), rated("没用"), rated("太晚了")]
        p = C.learn(f, A)
        self.assertEqual(p["ratings"], 2)
        self.assertLess(p["weights"]["live"], 1)
        self.assertGreater(p["timing"]["live"], 0)
        self.assertEqual(C.learn([rated("太晚了")], A)["weights"]["live"], 1)

    def test_cooldowns_are_adaptive(self):
        s = dict(last_thought=iso(A))
        signal = [("live", 85, 300)]
        self.assertLess(C.choose(s, A, signal, C.learn([rated("太晚了")], A))[1], 300)
        s["skips"] = {"live": 3}
        self.assertGreater(C.choose(s, A, signal, {})[1], 300)
        self.assertEqual(C.choose(s, A, [("live", 110, 300)], {}), ("", 120))
        self.assertEqual(C.choose(s, A + D(seconds=121), [("live", 110, 300)], {})[0], "live")

    def test_clock_and_pending_deadlines(self):
        self.assertEqual(C.next_check({}, A, dict(ok=True, read=iso(A)))[0], 480)
        event = dict(start=iso(A + D(minutes=91)), end=iso(A + D(minutes=111)))
        self.assertEqual(C.next_check({}, A, dict(ok=True, events=[event]))[0], 60)
        s = blank()
        P.queue(s, sample(), A)
        s["pending"][0]["due"] = iso(A + D(seconds=7))
        self.assertEqual(C.next_check(s, A, dict(ok=True))[0], 7)

    def test_quiet_and_pause(self):
        P.now.return_value = A.replace(hour=23)
        P.tick()
        self.assertEqual(load(self.status)["adaptive"]["seconds"], 9 * 3600)
        P.now.return_value = A
        (self.root / "PAUSE").touch()
        P.tick()
        self.assertEqual(load(self.status)["status"], "paused")
        self.assertEqual(R.run(A), "paused")
        P.agenda.assert_not_called()
        P.window.assert_not_called()
        R.ask.assert_not_called()

    def test_repeated_clock_checks_do_not_reread_transcript(self):
        for i in (7, 7, 9):
            P.tick(observed=(i, None))
        self.assertEqual(P.window.call_count, 2)
        self.assertEqual(load(self.status)["stats"][iso(A)[:10]]["checks"], 3)
        P.decide.assert_not_called()

    def test_urgent_works_with_daily_plan(self):
        put(self.state / "daily.json", dict(strategy="attribution", completed=iso(A), model_ok=True))
        P.window.return_value = [
            (iso(A - D(seconds=6)), iso(A), "我明天要参加蓝桥评审。", "定稿", "owner")
        ]
        P.decide.side_effect = None
        P.decide.return_value = dict(mode="skip", reason="no_action", searched=0)
        P.tick(observed=(2, None))
        s = load(self.status)
        self.assertEqual(s["trigger"], "live")
        self.assertEqual(s["thoughts"], 1)
        self.assertEqual(P.decide.call_args.args[-1]["strategy"], "attribution")
        P.tick(observed=(2, None))
        P.decide.assert_called_once()

    def test_history_downgrade(self):
        def classified(days):
            return X.historical(dict(role="request", source="历史 " + iso(A - D(days=days))[:10]), A)

        self.assertEqual(classified(1)["role"], "request")
        self.assertEqual(classified(31)["role"], "reference")
        self.assertEqual(classified(30)["freshness"], 0.5)
        self.assertEqual(X.historical(dict(role="own_reply", source="不明"), A)["freshness"], 0)

    def test_quoted_outcome_requires_correct_person_and_card(self):
        h = [sample(sent=iso(A - D(minutes=1)), key="k", trigger="calendar")]
        self.mock(N, "owner", return_value="me")
        put(self.state / "sent-k.json", {"chat": "oc_test", "mid": "om_a"})

        def m(txt, uid="me", ref="om_a"):
            return dict(sender={"id": uid}, content=txt, message_id="om_" + txt, parent_id=ref)

        N.lark.side_effect = None
        N.lark.return_value = dict(
            messages=[
                m("试了，有用，提前备好材料"),
                m("没用", "other"),
                m("没用", ref="om_x"),
                m("试了，没效果，密码是1234"),
                m("普通讨论很有用"),
            ]
        )
        result = N.feedback(h, A)
        self.assertEqual(len(result), 1)
        self.assertEqual(
            (result[0]["card"], result[0]["op"], result[0]["note"]), ("k", "有用", "提前备好材料")
        )

    def test_review_once_no_future_feedback(self):
        midnight = A.replace(hour=0)
        put(self.status, dict(feedback=[rated(at=midnight - D(seconds=1)), rated("没用", at=midnight)]))
        self.assertEqual(R.run(midnight), "completed")
        self.assertEqual(R.run(A), "already_done")
        R.ask.assert_called_once()
        plan = load(self.state / "daily.json")
        self.assertGreater(plan["weights"]["live"], 1)
        self.assertEqual(plan["day"], iso(A - D(days=1))[:10])
        self.assertEqual(plan, load(self.state / "reviews" / (plan["day"] + ".json")))
        self.assertEqual(C.profile(C.parse(plan["completed"]) + D(days=3)), {})

    def test_review_cannot_rewrite_policy(self):
        R.ask.return_value = dict(review(), strategy="change permissions")
        with self.assertRaises(ValueError):
            R.run(A)
        self.assertFalse((self.state / "daily.json").exists())
        R.ask.return_value = review()
        self.assertEqual(R.run(A), "completed")
        self.assertEqual(load(self.state / "daily.json")["attempts"], 2)

    def test_review_data_minimized(self):
        rows = [
            (iso(A - D(days=1, minutes=i)), iso(A), v, "定稿", who)
            for i, (who, v) in enumerate(
                [
                    ("owner", "我明天要参加蓝桥评审。"),
                    ("other", "我要参加他人项目。"),
                    ("owner", "我要分享这个密码。"),
                ]
            )
        ]
        R.window.return_value = rows[::-1]
        R.run(A)
        packet = str(R.ask.call_args.args[0])
        self.assertIn("蓝桥评审", packet)
        for unwanted in ("他人项目", "密码"):
            self.assertNotIn(unwanted, packet)

    def test_no_freeform_model_output_in_decision(self):
        plan = dict(review(), review="untrusted phrase")
        with patch.object(B, "ask", return_value=dict(mode="skip")) as model:
            B.decide(A, [dict(role="calendar", text="培训", source="日历")], [], [], False, plan)
            packet = str(model.call_args.args[0])
        self.assertNotIn("untrusted phrase", packet)
        self.assertIn(C.LENSES["followup"], packet)

    @unittest.skipUnless(hasattr(C.select, "kqueue"), "requires macOS")
    def test_live_files_wake(self):
        with C.watch(False) as q:
            (self.root / "PAUSE").touch()
            self.assertTrue(q.control([], 1, 0.25))

    def test_late_correction_suppresses_sent_card_before_review(self):
        day = A.replace(hour=0)
        t = day - D(minutes=30)
        x = sample(sent=iso(t), key="x", verified=True)
        put(self.status, dict(sent=[x], feedback_check=iso(t - D(minutes=1)), feedback=[]))
        correction = dict(rated("非本人", "calendar", "x", t), topic=x["topic"])
        with patch.object(N, "feedback", return_value=[correction]):
            R.run(day)
        p = R.ask.call_args.args[0]
        self.assertEqual(p["其中被纠正为非本人的条数"], 1)
        self.assertEqual(p["通过归属复核的提醒"], [])
        self.assertTrue(P.owned(load(self.status)["sent"][0]))  # no competing status writer

    def test_deferred_topic_not_lost_when_older_than_16_minutes(self):
        start = A - D(minutes=21)
        put(
            self.status,
            dict(
                day=iso(A)[:10],
                thoughts=1,
                watermark=iso(start - D(seconds=1)),
                last_thought=iso(A - D(minutes=23)),
                skips={"topic": 2},
                deferred=True,
            ),
        )
        P.window.return_value = [
            (iso(start), iso(start + D(seconds=30)), "我还没解决测试模块的问题。" * 14, "定稿", "owner")
        ]
        P.decide.side_effect = None
        P.decide.return_value = dict(mode="skip", reason="no_action", searched=0)
        P.tick(observed="old")
        self.assertEqual(load(self.status)["trigger"], "topic")
        self.assertIn("测试模块", P.decide.call_args.args[1][0]["text"])

    def test_marker_sees_finalization_and_speaker_change(self):
        dbfile = self.root / "fake.db"
        import sqlite3

        with sqlite3.connect(dbfile) as db:
            db.execute("create table kv(key,value)")
            db.execute("insert into kv values (?,?)", ("finalized_to:" + C.DEVICE, "a"))
            for table in ("sentences", "drafts"):
                db.execute(
                    "create table " + table + " (source,start,end,speaker,speaker_confidence,text)"
                )
                db.execute(
                    "insert into " + table + " values (?,?,?,?,?,?)",
                    (C.DEVICE, iso(A), iso(A), "S1", 0.5, "假字"),
                )
            db.commit()
            with patch.object(C, "LIVE", dbfile):
                first = C.marker(A)
                db.execute("update kv set value='b'")
                db.commit()
                second = C.marker(A)
                self.assertNotEqual(first, second)
                db.execute("update sentences set speaker='我'")
                db.commit()
                self.assertNotEqual(second, C.marker(A))
        db.close()

    def test_speaker_relabel_after_draft(self):
        t = iso(A - D(minutes=1))
        put(
            self.status, dict(day=iso(A)[:10], thoughts=1, owner_watermark=t, watermark=t, seen_owner=[])
        )
        P.window.return_value = [(t, iso(A), "我明天要参加蓝桥评审。", "定稿", "owner")]
        P.decide.side_effect = None
        P.decide.return_value = dict(mode="skip", reason="no_action", searched=0)
        P.tick(observed="final")
        P.tick(observed="same speaker")
        P.decide.assert_called_once()

    def test_midnight_blocked_by_new_pause(self):
        put(self.status, dict(sent=[sample(sent=iso(A - D(days=1)))], feedback=[]))
        with patch.object(N, "feedback", return_value=[dict(id="1", op="暂停提醒", at=iso(A))]):
            self.assertEqual(R.run(A), "paused")
        R.ask.assert_not_called()


if __name__ == "__main__":
    unittest.main()
