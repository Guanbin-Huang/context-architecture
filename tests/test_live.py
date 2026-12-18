"""No account, real CLI, database or network is used."""

import sys, json, unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import ingest


class History(unittest.TestCase):
    source = "b" * 64

    def page(self, left, right, cut=False, **override):
        m = dict(
            live=True,
            source_id=self.source,
            talker="room",
            since=str(left),
            until=str(right),
            shards_discovered=["x"],
            shards_searched=["x"],
            databases_read={"x": {}},
            count=1,
            truncated=cut,
        )
        m.update(override)
        r = dict(shard="x", create_time=str(left), sender_wxid="self", is_sender=True)
        return SimpleNamespace(stdout=json.dumps(dict(meta=m, rows=[r])))

    def test_split(self):
        with (
            patch.object(
                ingest.subprocess,
                "run",
                side_effect=[self.page(0, 4, True), self.page(0, 2), self.page(2, 4)],
            ) as cli,
            patch.object(ingest, "enqueue") as write,
        ):
            ingest.live_history("room", 0, 4, self.source, "self")
            self.assertEqual(cli.call_args.args[0][:4], ["wechat-cli", "live", "history", "room"])
            self.assertEqual(cli.call_args.kwargs["env"]["WECHAT_CLI_EXPECTED_SOURCE"], self.source)
            self.assertEqual(
                [row["create_time"] for row in next(iter(write.call_args.args[0].values()))],
                ["0", "2"],
            )

    def test_fail_closed(self):
        for kw in [
            dict(source_id="a" * 64),
            dict(shards_searched=[]),
            dict(talker="other"),
            dict(cut=True),
            dict(databases_read={}),
        ]:
            with (
                patch.object(ingest.subprocess, "run", return_value=self.page(0, 1, **kw)),
                patch.object(ingest, "enqueue") as write,
            ):
                with self.assertRaises(ValueError):
                    ingest.live_history("room", 0, 1, self.source, "self")
                write.assert_not_called()


class Creator(unittest.TestCase):
    def test_identity_and_sources(self):
        import creator, tempfile

        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "manifest.json").write_text('{"sec_user_id":"self"}')
            f = p / "data/normalized"
            f.mkdir(parents=True)
            at = "2030-04-08T18:00:00+08:00"
            (f / "videos.json").write_text(
                json.dumps([dict(aweme_id="1", description="演练", published_at=at)])
            )
            (f / "comments.jsonl").write_text(
                json.dumps(dict(aweme_id="1", comment_id="2", created_at=at, content="提问"))
            )
            with self.assertRaises(ValueError):
                list(creator.records(p, "other"))
            rows = list(creator.records(p, "self"))
            self.assertEqual(
                [(r["title"], r["mine"]) for r in rows], [("发布文案", True), ("作品评论", False)]
            )


class PhoneBridge(unittest.TestCase):
    def test_switch_rejects_preview_and_changed_history(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "mobile", Path(ingest.__file__).parent / "recording/bridge/read.py"
        )
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        contact = lambda s: dict(
            meta=dict(live=True, source_id=s * 64),
            rows=[dict(username="same", nickname="demo")],
            truncated=False,
        )
        with patch.object(bridge, "live", return_value=contact("a")):
            draft = bridge.run(dict(name="demo"))
        request = dict(draft, day="2020-01-01")
        for sequence in [
            [contact("b")],
            [contact("a"), dict(meta=dict(live=True, source_id="b" * 64, talker="same"))],
        ]:
            with patch.object(bridge, "live", side_effect=sequence), self.assertRaises(ValueError):
                bridge.run(request)
