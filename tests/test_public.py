"""Integration checks using synthetic data, a mock CLI and isolated local directories."""

import hashlib, json, os, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
import ingest, sources, settings, sync, common


class Public(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def run_cli(self, *args, ok=True):
        p = subprocess.run(
            [sys.executable, "-B", str(BASE / "contextctl.py"), *args],
            env=dict(os.environ, CONTEXT_HOME=str(self.root)),
            capture_output=True,
            text=True,
        )
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        else:
            self.assertNotEqual(p.returncode, 0)
        return p.stdout

    def init(self):
        self.run_cli("init")
        f = self.root / "config.json"
        cfg = json.loads(f.read_text())
        cfg["wechat"]["account"] = "synthetic"
        f.write_text(json.dumps(cfg))

    def test_demo_has_one_machine_readable_result(self):
        out = subprocess.check_output(
            [sys.executable, "-B", str(BASE / "contextctl.py"), "demo"], stderr=subprocess.STDOUT
        )
        result = json.loads(out)
        self.assertTrue(result["verified"])
        self.assertEqual(result["added_on_replay"], 0)

    def test_source_timeline(self):
        self.init()
        self.run_cli("ingest", BASE / "examples/sample.jsonl")
        self.run_cli("map", BASE / "examples/meeting.json", BASE / "examples/meeting-map.json")
        a = json.loads(self.run_cli("search", "蓝桥评审", "--exact", "--timeline"))
        self.assertEqual(
            [e["source"] for e in a], ["wechat", "meeting", "recording", "session", "meeting"]
        )
        self.assertEqual(len(json.loads(self.run_cli("open", str(a[0]["document"])))), 1)
        self.assertEqual(json.loads(self.run_cli("status"))["messages"], 6)

    def test_do_not_automatically_process_chat(self):
        self.init()
        self.run_cli("signals", BASE / "examples/sample.jsonl", ok=False)
        self.assertFalse((self.root / "state/references.json").exists())
        for cmd in ("tick", "reflect", "serve"):
            self.run_cli(cmd, ok=False)

    def test_pinned_recipient(self):
        with (
            patch.object(common, "S", self.root),
            patch.object(common, "lock", return_value=__import__("contextlib").nullcontext()),
        ):
            with patch.object(common, "OWNER", "one"):
                common.bind_owner()
            with patch.object(common, "OWNER", "two"):
                with self.assertRaises(RuntimeError):
                    common.bind_owner()

    def test_remote_mismatch_sends_no_content(self):
        with (
            patch.dict(sync.ARCH, remote="archive", store_id="test"),
            patch.dict(sync.WX, account="fake"),
            patch.object(
                sync.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"wrong\n")
            ) as f,
        ):
            with self.assertRaises(RuntimeError):
                sync.remote("import", b"not transmitted")
            f.assert_called_once()
            self.assertEqual(f.call_args.kwargs["input"], b"")

    def test_importer_proof(self):
        def fake(argv, **kw):
            dst = Path(argv[argv.index("--out") + 1])
            content = b""
            (dst / "messages.jsonl").write_bytes(content)
            rec = {
                "messages_sha256": hashlib.sha256(content).hexdigest(),
                "chat": "abc",
                "count": 0,
                "window_exhausted": True,
                "pages": [{"truncated": False}],
                "since": 0,
                "until": 86400,
                "snapshot": {
                    "live": True,
                    "talker": "abc",
                    "account_wxid": "different",
                    "shards_discovered": ["one"],
                    "shards_searched": ["one"],
                    "databases_read": {"one": {"stat_fence_passed": True}},
                },
            }
            (dst / "manifest.json").write_text(json.dumps(rec))
            return subprocess.CompletedProcess([], 0)

        with (
            patch.dict(ingest.WX, account="owner", live_directory=""),
            patch.object(ingest, "ROOT", self.root),
            patch.object(ingest.subprocess, "run", side_effect=fake),
        ):
            with self.assertRaisesRegex(ValueError, "Unverified"):
                ingest.cli_export("abc", "2030-01-01", "2030-01-02")

    def test_session_drops_tools(self):
        f = self.root / "session.jsonl"

        def entry(role):
            return json.dumps(
                dict(
                    timestamp="2030-01-01T00:00:00Z",
                    type="response_item",
                    payload=dict(
                        type="message", role=role, content=[dict(type="input_text", text="demo")]
                    ),
                )
            )

        f.write_text("\n".join(map(entry, ("user", "system", "assistant", "tool"))))
        self.assertEqual([v["mine"] for v in sources.codex(f, "lab")], [True, False])
