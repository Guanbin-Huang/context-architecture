import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
"""Regression cases for separating a friend's problem from the owner's."""
import unittest
from unittest.mock import patch
from test_proactive import A, sample, blank
from common import iso, dt
import proactive as P, context as C, brain as B, notify as N


def old(**overrides):
    x = sample(
        topic="示例产品演示",
        action="下次给同事开场做五分钟试讲",
        why="同事们没有空推进这个项目",
        ready="请确认同事是否有时间试讲。",
        basis="scene",
        value=100,
        confidence=100,
        sources=["Jarvis 04-15 18:32 定稿"],
        refs=[1],
        events=[],
    )
    x.pop("proof", None)
    x.update(overrides)
    return x


def appointment():
    return C.time_context(
        {
            "events": [
                dict(
                    title="蓝桥评审",
                    start="2030-04-15T18:00:00",
                    end="2030-04-15T19:00:00",
                    busy=True,
                )
            ]
        },
        A,
    )[2][0]


class Ownership(unittest.TestCase):
    def test_scene_cannot_push_or_save(self):
        for basis in ("scene", "personal"):
            for mode in ("after", "save", "now"):
                s = blank()
                self.assertFalse(P.queue(s, old(basis=basis, mode=mode), A))
                self.assertFalse(s["notes"] or s["pending"])

    def test_speaker_boundary(self):
        rows = [
            ("2030-04-15T16:30:01", "", "我明天给同事做五分钟试讲。", "定稿", "朋友"),
            ("2030-04-15T16:30:03", "", "我认同这个思路。", "定稿", "owner"),
            ("2030-04-15T16:30:09", "", "我要给我的学员做蓝桥评审。", "定稿", "owner"),
        ]
        out = C.clips(rows)
        self.assertFalse(any("同事" in i["text"] and "蓝桥评审" in i["text"] for i in out))
        self.assertTrue(any("同事" in i["text"] and i.get("role") == "other" for i in out))

    def test_spoofed_owner_label(self):
        items = [
            dict(
                source="Jarvis 04-15 16:59 临时",
                text="〔疑似本人〕我明天给同事做演示",
                role="draft",
            )
        ]
        with patch.object(
            B, "ask", return_value=old(mode="now", basis="personal", owner_ref=1, subject="同事")
        ):
            r = B.decide(A, items, [], [], False)
        self.assertEqual(r["mode"], "skip")

    def test_old_receipt_cannot_resend(self):
        with patch.object(N, "owner", side_effect=AssertionError("recipient lookup must not run")):
            with self.assertRaises(ValueError):
                N.deliver(old())

    def test_no_unverified_notes_in_digest(self):
        s = blank()
        s["notes"] = [old(until="2099-12-31T23:59:59")]
        with patch.object(N, "_send") as send, patch.object(N, "ROOT") as root:
            root.__truediv__.return_value.exists.return_value = False
            N.send_digest(s, {"id": "abc"})
            self.assertNotIn("试讲", send.call_args.args[1])

    def test_do_not_snooze_old_scene(self):
        s = blank()
        s["sent"] = [old(until="2099-12-31T23:59:59", verified=True)]
        with patch.object(
            P, "feedback", return_value=[dict(topic="旧话题", op="晚点提醒", id="f", at=iso(A))]
        ):
            P.collect_feedback(s, A, True)
        self.assertFalse(s["pending"])

    def test_unrelated_owner_material(self):
        r = old(basis="personal", refs=[1, 2], owner_ref=2, subject="五分钟试讲")
        with patch.object(B, "ask", return_value=r):
            result = B.decide(
                A,
                [
                    dict(
                        source="Jarvis 04-15 16:58 临时",
                        text="我要给同事做五分钟试讲",
                        role="other",
                    ),
                    appointment(),
                ],
                [],
                [],
                False,
            )
        self.assertEqual(result["mode"], "skip")

    def test_voice_needs_independent_confirmation(self):
        items = [
            dict(
                source="Jarvis 04-15 16:59 定稿",
                role="owner",
                text="我要给学员做蓝桥评审，现在要先明确题目。",
            )
        ]
        with patch.object(B, "ask", return_value=sample(refs=[1], owner_ref=1)):
            self.assertEqual(B.decide(A, items, [], [], False)["mode"], "skip")

    def test_other_people_only_supply_ideas(self):
        items = [
            dict(source="Jarvis 04-15 16:55 定稿", text="客户明天来做试讲", role="other"),
            dict(source="Jarvis 04-15 16:56 定稿", text="我认同这个想法", role="owner"),
            dict(
                source="Jarvis 04-15 16:59 定稿",
                text="我要给学员做蓝桥评审，先和面试官明确评分标准。",
                role="owner",
            ),
            appointment(),
        ]
        for primary in (3, 4):
            with (
                patch.object(B, "ask", return_value=sample(refs=[1, 2, 3, 4], owner_ref=primary)),
                patch.object(B, "audit", return_value=True) as check,
            ):
                r = B.decide(A, items, [], [], False)
                self.assertTrue(P.queue(blank(), r, A))
                self.assertEqual(
                    {x["role"] for x in check.call_args.args[-1]}, {"owner", "calendar"}
                )
                self.assertFalse(P.accepted(dict(r, ready="给企业同事做一个演示")))

    def test_voice_plus_my_past_project(self):
        items = [
            dict(
                source="Jarvis 本人定稿", role="owner", text="我要给新学员做蓝桥评审，明天就开始。"
            ),
            dict(source="历史本人指令", role="request", text="帮我安排求职蓝桥评审"),
        ]
        with (
            patch.object(B, "ask", return_value=sample(refs=[1, 2], owner_ref=1)),
            patch.object(B, "audit", return_value=True),
        ):
            self.assertTrue(P.accepted(B.decide(A, items, [], [], False)))
        items[0]["text"] = "朋友说我明天要给学员做蓝桥评审。"
        with patch.object(B, "ask", side_effect=AssertionError("reported speech")):
            self.assertEqual(B.decide(A, items, [], [], False)["mode"], "skip")

    def test_untrusted_scene_disguised_with_title(self):
        x = old(
            action="借蓝桥评审的名义给客户做试讲",
            basis="personal",
            subject="蓝桥评审",
            owner_ref=1,
            refs=[1],
        )
        with patch.object(B, "ask", return_value=x), patch.object(B, "audit", return_value=False):
            r = B.decide(A, [appointment()], [], [], False)
        self.assertEqual(r["mode"], "skip")

    def test_draft_and_final_are_separate(self):
        self.assertNotEqual(C.speaker_key(False, "我", 0.95), "owner")
        self.assertNotEqual(C.speaker_key(True, "朋友", 0.95), "owner")
        self.assertNotEqual(C.speaker_key(True, "我", 0.5), "owner")
        self.assertEqual(C.speaker_key(True, "我", 0.81), "owner")

    def test_feedback_marks_not_mine(self):
        s = blank()
        s["sent"] = [sample(sent=iso(A), verified=True)]
        s["notes"] = [sample(mode="save")]
        s["pending"] = [sample()]
        f = dict(op="非本人", id="new", topic=s["sent"][0]["topic"], at=iso(A))
        with patch.object(P, "feedback", return_value=[f]):
            P.collect_feedback(s, A, True)
        self.assertFalse(s["pending"] or s["notes"] or P.owned(s["sent"][0]))

    def test_other_person_cannot_cancel_owner_plans(self):
        card = sample(created=iso(A))

        def says(who, txt):
            return P.cancelled(card, [(iso(A + dt.timedelta(seconds=2)), "", txt, "定稿", who)])

        self.assertFalse(says("other:朋友", "蓝桥评审取消了"))
        self.assertFalse(says("owner", "读书会取消了"))
        self.assertTrue(says("owner", "蓝桥评审取消了"))

    def test_reply_controls_the_correct_message(self):
        history = [dict(topic=k, key=k, sent=iso(A)) for k in ("a", "b")]
        fake = {
            "messages": [
                dict(
                    message_id="reply",
                    parent_id="om_a",
                    sender={"id": "me"},
                    content="这是 朋友的业务，跟我没关系",
                ),
                dict(message_id="om_b"),
            ]
        }

        def receipt(path):
            return dict(chat="oc_test", mid="om_" + path.stem[-1])

        with (
            patch.object(N, "owner", return_value="me"),
            patch.object(N, "load", side_effect=receipt),
            patch.object(N, "lark", return_value=fake),
        ):
            reply = N.feedback(history, A)[0]
        self.assertEqual((reply["topic"], reply["op"]), ("a", "非本人"))

    def test_endorsement_then_new_personal_task(self):
        rows = [
            (
                "2030-04-15T16:30:01",
                "",
                "我认同他的想法。但我明天要给自己的学员做蓝桥评审。",
                "定稿",
                "owner",
            )
        ]
        self.assertTrue(P.commitment(C.clips(rows)[0]))
