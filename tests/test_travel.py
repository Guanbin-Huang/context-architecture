import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
"""Synthetic clocks and messages only. Never calls live APIs in tests."""
import unittest, tempfile
from unittest.mock import patch, Mock
from travel import *
import travel_delivery as D, travel_sources as S, travel_mirror as M

DAY = "2026-01-06"
T = lambda hm: clock(DAY, hm)
AT = T("09:26")
FIX = """0.30 0.17 错误站
0.30 0.80 另一错误站
0.534 0.509 白 G999、计划2小时出发
0.578 0.121 11:53
0.604 0.110 示例东
0.580 0.407 1月6日（周二）
0.603 0.407 历时6小时35分
0.579 0.680 18:28
0.604 0.713 示例南
0.605 0.879 乘车码
0.640 0.167 检票口：21A
0.665 0.256 座位号：10车06A 二等座"""


def sample():
    return parse_ticket(FIX, AT)


def row(i, t="", mine=True):
    return dict(
        shard="x",
        local_id=str(i),
        server_id=str(i),
        create_time=AT + i,
        display_text=t,
        is_sender=mine,
        sender_wxid="owner" if mine else "other",
        local_type=1 if t else 3,
    )


class Alerts(unittest.TestCase):
    def setUp(self):
        self.c = connect(":memory:")
        self.cfg = dict(
            wx_self=H("owner"), channels={"ch": "personal"}, passenger_hashes=[H("试验员")]
        )
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        p = patch.object(D, "STATE", self.dir)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        self.c.close()
        self.temp.cleanup()

    def add(self, msg="img1", **kwargs):
        return register(self.c, sample(), "wx_manual", "ch", msg, AT, AT, confirmed=True, **kwargs)

    def test_card_crop_time(self):
        a = sample()
        self.assertEqual(
            (a["code"], a["origin"], a["dest"], a["gate"], a["depart"]),
            ("G999", "示例东", "示例南", "21A", T("11:53")),
        )
        self.assertIsNone(parse_ticket(FIX.replace("18:28", "18:25"), AT))
        self.assertIsNone(parse_ticket(FIX + FIX, AT))

    def test_leave_time(self):
        self.add()
        self.assertFalse(due(self.c, T("09:49")))
        r = due(self.c, T("09:50"))
        self.assertEqual(len(r), 1)
        self.assertIn("11:00", render(r[0], T("09:50")))
        self.assertNotIn("06A", render(r[0], AT))
        self.assertEqual(due(self.c, T("10:05")), [])

    def test_no_duplicate(self):
        self.add()
        self.add("img2")
        k = due(self.c, T("09:50"))[0]["k"]
        send = Mock(return_value={"message_id": "om_test", "chat_id": "oc_self"})
        for expected in ["verified", "skipped"]:
            self.assertEqual(
                D.send_one(self.c, k, T("09:51"), "self", send, lambda *a: True), expected
            )
        self.assertEqual(send.call_count, 1)

    def test_unknown_no_repeat(self):
        self.add()
        k = due(self.c, T("09:50"))[0]["k"]
        send = Mock(side_effect=TimeoutError)
        self.assertEqual(D.send_one(self.c, k, T("09:51"), "self", send), "unknown")
        self.assertFalse(due(self.c, T("09:52")))

    def test_no_repeat_bad_receipt(self):
        self.add()
        k = due(self.c, T("09:50"))[0]["k"]
        send = Mock(return_value={"message_id": "om_test", "chat_id": "oc_self"})
        self.assertEqual(
            D.send_one(self.c, k, T("09:51"), "self", send, Mock(side_effect=ValueError)), "sent"
        )
        self.assertFalse(due(self.c, T("09:52")))

    def test_rebook(self):
        e = self.add()
        new = dict(sample(), depart=T("13:53"))
        register(self.c, new, "wx_verified", "ch", "new", AT + 4, AT + 4, confirmed=True, replace=e)
        self.assertFalse(due(self.c, T("09:50")))
        self.assertEqual(len(due(self.c, T("11:50"))), 1)
        self.add()
        self.assertFalse(due(self.c, T("09:50")))

    def test_cancel(self):
        e = self.add()
        feedback(self.c, e, "cancelled", "control", AT + 5)
        self.add()
        self.assertFalse(due(self.c, T("09:50")))

    def test_pause(self):
        self.add()
        put(self.c, "pause", True)
        k = due(self.c, T("09:50"))[0]["k"]
        self.assertEqual(D.send_one(self.c, k, T("09:50"), "u"), "paused")
        self.assertFalse(claim(self.c, k, T("09:50")))

    def test_reject_other(self):
        f = Mock(return_value=FIX)
        S.source_rows(
            self.c, self.cfg, "ch", [row(1, mine=False), row(2, "这是我的高铁G999")], AT + 11, f
        )
        S.source_rows(self.c, self.cfg, "ch", [row(3), row(4, "朋友的高铁票")], AT + 11, f)
        self.assertFalse(f.called)

    def test_ambiguous_card(self):
        S.source_rows(self.c, self.cfg, "ch", [row(1), row(2, "改时间了")], AT + 11, lambda *a: FIX)
        self.assertEqual([r["kind"] for r in due(self.c, AT + 12)], ["check"])
        self.assertNotIn("示例", render(due(self.c, AT + 12)[0], AT + 12))

    def test_identity_and_gate(self):
        z = dict(
            meta=dict(
                live=True,
                source_id="m",
                talker="x",
                shards_discovered=["a", "b"],
                shards_searched=["a"],
                databases_read=["a", "b"],
                truncated=False,
            )
        )
        with self.assertRaises(ValueError):
            S.validate(z, dict(wx_source="m"), "x")
        with self.assertRaises(ValueError):
            register(self.c, sample(), "wx", "ch", "id", AT, AT)

    def test_mini_no_sender(self):
        self.add()
        d = M.snapshot(self.c, AT)
        self.assertEqual(d["owner"], "air")
        for _ in range(2):
            self.assertTrue(M.accept(d, self.dir / "trip.json"))
        self.assertEqual(len(load(self.dir / "trip.json")["events"]), 1)
        for t in ("sender_wxid", "seat", "channel", "wxid_", "message_id"):
            self.assertNotIn(t, json.dumps(d))

    def test_cancel_parser(self):
        self.add()
        r = row(2, "我不坐这趟了")
        S.source_rows(self.c, self.cfg, "ch", [r], AT + 3)
        self.assertFalse(due(self.c, T("09:50")))

    def test_no_imagined_changes(self):
        self.add()
        for i, word in enumerate(["我没改签", "我要改签吗", "我同事改签了", "我在看改签规则"], 1):
            S.source_rows(self.c, self.cfg, "ch", [row(650 + i, word)], AT + 750)
        self.assertTrue(due(self.c, T("09:50")))
        S.source_rows(self.c, self.cfg, "ch", [row(682, "我已改签了")], AT + 801)
        self.assertFalse(due(self.c, T("09:50")))

    def test_immediate_change_without_card(self):
        self.add()
        S.source_rows(self.c, self.cfg, "ch", [row(45, "我改签了")], AT + 55)
        self.assertFalse(due(self.c, T("09:50")))

    def test_back_to_original(self):
        e = self.add()
        new = dict(sample(), depart=T("13:53"))
        e2 = register(
            self.c, new, "wx_verified", "ch", "i2", AT + 60, AT + 60, confirmed=True, replace=e
        )
        e3 = register(
            self.c,
            sample(),
            "wx_verified",
            "ch",
            "i3",
            AT + 120,
            AT + 120,
            confirmed=True,
            replace=e2,
        )
        self.assertEqual(e, e3)
        self.assertEqual(len(due(self.c, T("09:50"))), 1)
        self.assertFalse(due(self.c, T("11:50")))

    def test_unconfirmed_does_not_override(self):
        self.add()
        S.candidate(
            self.c, "ch", "xx", AT + 1, dict(sample(), depart=T("13:53")), AT + 1, self.add()
        )
        self.assertEqual(len([e for e in due(self.c, T("09:50")) if e["kind"] == "rail"]), 1)

    def test_foreign_passenger(self):
        S.source_rows(
            self.c,
            self.cfg,
            "ch",
            [row(1), row(2, "我的高铁G999")],
            AT + 11,
            lambda *a: FIX + "\n0.680 0.400 乘车人：另外一位",
        )
        self.assertEqual(self.c.execute("select count(*) from events").fetchone()[0], 0)

    def test_own_verified(self):
        S.source_rows(
            self.c,
            self.cfg,
            "ch",
            [row(1), row(2, "我的高铁G999")],
            AT + 11,
            lambda *a: FIX + "\n0.680 0.400 乘车人：试验员",
        )
        self.assertEqual(due(self.c, T("09:50"))[0]["kind"], "rail")

    def test_flight(self):
        r = S.parse_flight(
            "登机牌\n航班号：AB1234\n日期：2026-01-06\n起飞时间：17:00\n出发机场：测试机场\n到达机场：其他机场\n",
            AT,
        )
        self.assertEqual(r["kind"], "flight")
        self.assertTrue(any(s == "leave" and t == T("13:30") for s, t, _ in slots(r, AT)))

    def test_calendar(self):
        r = dict(
            summary="面试",
            self_rsvp_status="needs_action",
            event_id="example",
            start_time=dict(datetime=local(T("12:00")).isoformat()),
        )
        self.assertIsNone(S.event_for_calendar(r, AT))
        r["self_rsvp_status"] = "accept"
        self.assertEqual(S.event_for_calendar(r, AT)["kind"], "interview")
        self.assertIsNone(S.event_for_calendar(dict(r, summary="面试培训"), AT))
        self.assertIsNone(S.event_for_calendar(dict(r, status="cancelled"), AT))

    def test_respondent_pin(self):
        e = self.add()
        put(self.c, "linked:om_1", dict(event=e, rev=1, when=AT))
        x = dict(
            message_id="om_2",
            chat_id="oc_chat",
            sender={"id": "other"},
            content="已出发",
            parent_id="om_1",
        )
        S.feedback_message(self.c, "u", "oc_chat", x, AT + 10)
        self.assertTrue(due(self.c, T("09:50")))
        x.update(sender={"id": "u"})
        S.feedback_message(self.c, "u", "oc_chat", x, AT + 10)
        self.assertFalse(due(self.c, T("09:50")))

    def test_downgrade(self):
        import reflect, notify, contextlib

        (self.dir / "reviews").mkdir()
        write(
            self.dir / "status.json",
            dict(
                sent=[dict(sent=stamp(AT - 86400).replace(" ", "T") + ":00", key="old")],
                feedback=[],
            ),
        )
        with (
            patch.object(reflect, "S", self.dir),
            patch.object(reflect, "ROOT", self.dir),
            patch.object(reflect, "lock", lambda x: contextlib.nullcontext()),
            patch.object(reflect, "window", return_value=[]),
            patch.object(notify, "feedback", side_effect=RuntimeError),
            patch.object(reflect, "ask", side_effect=RuntimeError),
        ):
            self.assertEqual(reflect.run(local(AT).replace(tzinfo=None)), "degraded")
            result = load(self.dir / "daily.json")
            self.assertFalse(result["model_ok"])
            self.assertEqual(set(result["errors"]), {"model", "feedback"})

    def test_air_is_only_transport(self):
        import proactive

        self.add()
        write(self.dir / "travel.json", M.snapshot(self.c, AT))
        with patch.object(proactive, "S", self.dir):
            self.assertTrue(proactive.reserved(dict(topic="高铁 G999"), local(AT)))
            self.assertFalse(proactive.reserved(dict(topic="高铁 G9991"), local(AT)))

    def test_denied_change_with_new_photo(self):
        self.add()
        original = FIX.replace("1月6日", "1月7日") + "\n0.680 0.400 乘车人：试验员"
        S.source_rows(
            self.c,
            self.cfg,
            "ch",
            [row(1), row(2, "我的高铁 G999，我没改签")],
            AT + 11,
            lambda *a: original,
        )
        self.assertEqual(
            [z["kind"] for z in due(self.c, T("09:50")) if z["kind"] != "check"], ["rail"]
        )

    def test_real_change_with_original_in_window(self):
        self.add(S.msgid(row(0)))
        S.source_rows(self.c, self.cfg, "ch", [row(0), row(32, "我改签了")], AT + 40)
        self.assertFalse(due(self.c, T("09:50")))

    def test_dispatch_checks_latest_reply(self):
        self.add()
        put(self.c, "bot_chat", "oc_self")
        with (
            patch.object(D, "config", return_value=dict(armed=True, air_fp="pin")),
            patch.object(D, "connect", return_value=self.c),
            patch.object(D, "now", return_value=T("09:50")),
            patch.object(D, "identity", return_value=("self", "pin")),
            patch.object(S, "scan_channel"),
            patch.object(
                S, "read_feedback", side_effect=lambda c, cfg, at: put(c, "pause", True)
            ) as check,
            patch.object(D, "send_one") as out,
        ):
            D.run()
            check.assert_called_once()
            out.assert_not_called()

    def test_only_allowlisted_history(self):
        with (
            patch.object(S, "wx", side_effect=AssertionError) as service,
            patch.object(S, "scan_channel") as hist,
            patch.object(S, "calendar"),
            patch.object(M, "sync"),
            patch.object(S, "now", return_value=AT),
        ):
            S.refresh(self.c, dict(self.cfg, air_fp="pin"))
            service.assert_not_called()
            hist.assert_called_once_with(self.c, dict(self.cfg, air_fp="pin"), "ch")

    def test_only_verified_chat_for_readback(self):
        receipt = dict(message_id="om_example", chat_id="oc_example")
        row = dict(message_id="om_example", content="准备出发", sender={"sender_type": "app"})
        with patch.object(
            D, "lark", side_effect=[{"messages": [row]}, {"messages": [row]}]
        ) as check:
            self.assertTrue(D.verify(receipt, "准备出发"))
            self.assertIn("oc_example", check.call_args.args)
        with patch.object(D, "lark", return_value={"messages": [dict(row, chat_id="oc_other")]}):
            self.assertFalse(D.verify(receipt, "准备出发"))

    def test_no_second_ask_for_known_card(self):
        self.add()
        S.source_rows(
            self.c, self.cfg, "ch", [row(2), row(3, "我买了高铁票")], AT + 5, lambda *a: FIX
        )
        self.assertFalse(due(self.c, AT + 10))

    def test_new_photo_and_literal_change(self):
        self.add()
        photo = FIX.replace("1月6日", "1月7日") + "\n0.680 0.400 乘车人：试验员"
        for _ in range(2):
            S.source_rows(
                self.c,
                self.cfg,
                "ch",
                [row(1), row(2, "我的高铁 G999"), row(3, "我改签了")],
                AT + 10,
                lambda *a: photo,
            )
        self.assertFalse(due(self.c, T("09:50")))
        self.assertEqual(len(due(self.c, T("09:50") + 86400)), 1)

    def test_background_model_outage_preserves_work(self):
        import proactive as P
        from test_cadence import Adapt
        from test_proactive import A

        f = Adapt("test_urgent_works_with_daily_plan")
        f.setUp()
        self.addCleanup(f.doCleanups)
        t = (A - dt.timedelta(seconds=6)).isoformat(timespec="seconds")
        P.window.return_value = [
            (t, A.isoformat(timespec="seconds"), "我明天要给学员做模拟面试。", "定稿", "owner")
        ]
        P.decide.side_effect = RuntimeError("codex exit 1")
        P.tick(observed="same")
        s = load(f.status)
        self.assertEqual(s["status"], "model_error")
        self.assertLess(s["watermark"], t)
        self.assertEqual(s["adaptive"]["seconds"], 300)
        self.assertEqual(s["error"], "RuntimeError")
        P.now.return_value = A + dt.timedelta(seconds=90)
        P.tick(observed="same")
        P.decide.assert_called_once()
        P.decide.side_effect = None
        P.decide.return_value = dict(mode="skip", reason="no_action", searched=0)
        P.now.return_value = A + dt.timedelta(seconds=302)
        P.tick(observed="same")
        self.assertEqual(P.decide.call_count, 2)
        self.assertEqual(load(f.status)["watermark"], t)
        self.assertEqual(load(f.status)["error"], "")
        P.deliver.assert_not_called()


class MirrorPause(unittest.TestCase):
    def test_resume_without_disclosing_trip(self):
        c = connect(":memory:")
        self.addCleanup(c.close)
        put(c, "mini_paused", True)
        reply = dict(ok=True, n=0, no_send=True, paused=False)
        with (
            patch.object(M.subprocess, "run", return_value=Mock(stdout=json.dumps(reply))) as ssh,
            patch.object(M, "snapshot", side_effect=AssertionError),
        ):
            S.refresh(c, dict(channels={}, mirror="example-host"))
            self.assertEqual(ssh.call_args.kwargs["input"], b"")
            self.assertTrue(ssh.call_args.args[0][-1].endswith(" status"))
            self.assertFalse(D.paused(c))
            put(c, "pause", True)
            S.refresh(c, dict(channels={}, mirror="example-host"))
            ssh.assert_called_once()

    def test_no_implicit_send_or_calendar(self):
        c = connect(":memory:")
        self.addCleanup(c.close)
        with (
            patch.object(D, "config", return_value=dict(armed="false")),
            patch.object(D, "connect", return_value=c),
            patch.object(D, "expire") as expire,
        ):
            D.run()
            expire.assert_not_called()
        with patch.object(S, "calendar") as agenda, patch.object(M, "sync") as sync:
            S.refresh(c, dict(channels={}))
            agenda.assert_not_called()
            sync.assert_not_called()
