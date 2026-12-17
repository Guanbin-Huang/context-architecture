import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
"""Offline tests. No data writes to recording, source archives or messaging."""
import unittest
from ownership import proof_for
from unittest.mock import patch
from common import dt, iso
import context as C, proactive as P, brain as B, notify as N

A = dt.datetime(2030, 4, 15, 17, 0)


def sample(**mod):
    r = dict(
        mode="after",
        topic="蓝桥评审安排",
        action="蓝桥评审前先把评分表准备好",
        why="评审即将开始需要统一标准",
        ready="请先说明具体场景和结果",
        subject="蓝桥评审",
        confidence=90,
        value=91,
        minutes=0,
        expires=60,
        basis="personal",
        refs_valid=True,
        sources=["飞书日历 04-15 18:00"],
        events=[],
    )
    r["proof"] = proof_for(r, [dict(source=r["sources"][0], role="calendar")])
    r.update(mod)
    return r


def blank():
    return dict(pending=[], sent=[], notes=[], feedback=[])


class Gating(unittest.TestCase):
    def setUp(self):
        self.s = blank()
        P.queue(self.s, sample(), A)
        self.x = self.s["pending"][0]

    def test_idle(self):
        self.assertTrue(P.eligible(self.s, self.x, A, False, False))

    def test_no_interrupt(self):
        for busy, talking in [(True, False), (False, True)]:
            self.assertFalse(P.eligible(self.s, self.x, A, busy, talking))

    def test_realtime(self):
        self.assertTrue(P.eligible(self.s, dict(self.x, mode="now"), A, False, True))

    def test_quiet(self):
        for hour in (0, 7, 23):
            t = A.replace(hour=hour)
            self.assertTrue(P.quiet(t))

    def test_stale(self):
        self.assertFalse(P.eligible(self.s, self.x, A + C.D(hours=1), False, False))
        self.assertFalse(P.eligible(self.s, dict(self.x, mode="now"), A + C.D(minutes=6), False, False))

    def test_pause(self):
        self.s["paused"] = True
        self.assertFalse(P.eligible(self.s, self.x, A, False, False))

    def test_repeated(self):
        self.assertFalse(P.queue(self.s, sample(), A))

    def test_no_source(self):
        self.assertFalse(P.accepted(sample(refs_valid=False)))

    def test_wrong_speaker(self):
        self.assertFalse(P.accepted(sample(basis="uncertain")))

    def test_sensitive(self):
        for s in ("密码错误", "先别记录", "这是验证码", "不要往外发", "API key"):
            self.assertEqual(C.clean(s), "")

    def test_saved(self):
        v = blank()
        self.assertFalse(P.queue(v, sample(mode="save", value=71), A))
        self.assertEqual(len(v["notes"]), 1)
        self.assertEqual(v["pending"], [])

    def test_reschedule(self):
        self.x["events"] = ["old-event"]
        with (
            patch.object(P, "agenda", return_value={"events": [], "ok": True}),
            patch.object(P, "deliver") as send,
        ):
            P.flush(self.s, A, False, False)
            self.assertEqual(self.s["pending"], [])
            send.assert_not_called()

    def test_identity(self):
        with patch("common.call", return_value='{"identities":{"user":{"openId":"ou_changed"}}}'):
            with self.assertRaises(RuntimeError):
                N.owner()

    def test_feedback(self):
        history = [dict(key="key", topic="新提醒", sent=iso(A))]
        fake = {
            "messages": [
                dict(message_id="om_tip", sender={"id": "bot"}, content="建议"),
                dict(message_id="om_control", sender={"id": "me"}, content="暂停提醒"),
                dict(message_id="om_other", sender={"id": "other"}, content="恢复提醒"),
            ]
        }
        with (
            patch.object(N, "owner", return_value="me"),
            patch.object(N, "load", return_value={"mid": "om_tip", "chat": "oc_a"}),
            patch.object(N, "lark", return_value=fake),
        ):
            self.assertEqual([r["op"] for r in N.feedback(history, A)], ["暂停提醒"])

    def test_retrieval_guard(self):
        records = [dict(source="飞书日历 04-15 16:45", role="calendar", text="试点企业如何演示")]
        response = sample(
            refs=[1],
            search=[dict(source="飞书", word="员工工资"), dict(source="飞书", word="试点企业")],
            mode="research",
        )
        with (
            patch.object(B, "ask", side_effect=[response, sample(refs=[1])]),
            patch.object(B, "gather", return_value=[]) as get,
        ):
            B.decide(A, records, [], [], False)
            get.assert_called_once_with([dict(source="飞书", word="试点企业")])


if __name__ == "__main__":
    unittest.main()
