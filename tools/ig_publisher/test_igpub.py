"""Tests for igpub against a local fake of the Instagram API. Run: python -m unittest -v"""
import datetime as dt
import http.server
import json
import os
import pathlib
import sys
import tempfile
import threading
import unittest
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import igpub  # noqa: E402


class FakeIG(http.server.BaseHTTPRequestHandler):
    calls = []
    media = []
    fail_comment = False
    polls = 0

    def log_message(self, *args):
        pass

    def _send(self, body, code=200):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        FakeIG.calls.append(("GET", url.path, dict(urllib.parse.parse_qsl(url.query))))
        if url.path == "/me/media":
            return self._send({"data": FakeIG.media})
        if url.path == "/container1":
            FakeIG.polls += 1
            return self._send({"status_code": "IN_PROGRESS" if FakeIG.polls < 2 else "FINISHED"})
        if url.path == "/media1":
            return self._send({"permalink": "https://www.instagram.com/reel/abc/"})
        self._send({"error": {"message": "unknown", "code": 100}}, 400)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        form = dict(urllib.parse.parse_qsl(self.rfile.read(length).decode()))
        FakeIG.calls.append(("POST", self.path, form))
        if self.path == "/me/media":
            return self._send({"id": "container1"})
        if self.path == "/me/media_publish":
            return self._send({"id": "media1"})
        if self.path == "/media1/comments":
            if FakeIG.fail_comment:
                return self._send({"error": {"message": "no permission", "code": 10}}, 400)
            return self._send({"id": "comment1"})
        self._send({"error": {"message": "unknown", "code": 100}}, 400)


class IgpubTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeIG)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        os.environ["IG_API_BASE"] = f"http://127.0.0.1:{cls.server.server_port}"
        os.environ["IG_ACCESS_TOKEN"] = "test-token"
        os.environ.pop("IG_USER_ID", None)
        os.environ["IG_MEDIA_BASE"] = "https://example.test/media"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        FakeIG.calls, FakeIG.media, FakeIG.fail_comment, FakeIG.polls = [], [], False, 0
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        (root / "queue").mkdir()
        (root / "ep").mkdir()
        (root / "ep" / "v.mp4").write_bytes(b"x")
        (root / "ep" / "c.jpg").write_bytes(b"x")
        self._saved = (igpub.REPO_ROOT, igpub.QUEUE_DIR, igpub.PUBLISHED_DIR)
        igpub.REPO_ROOT, igpub.QUEUE_DIR = root, root / "queue"
        igpub.PUBLISHED_DIR = root / "queue" / "published"
        self._sleep = igpub.time.sleep
        igpub.time.sleep = lambda s: None

    def tearDown(self):
        igpub.REPO_ROOT, igpub.QUEUE_DIR, igpub.PUBLISHED_DIR = self._saved
        igpub.time.sleep = self._sleep
        self.tmp.cleanup()

    def queue(self, when, **extra):
        entry = {"publish_at": when.isoformat(), "video": "ep/v.mp4", "cover": "ep/c.jpg",
                 "caption": "An octopus has 3 hearts", "first_comment": "A or B?", **extra}
        (igpub.QUEUE_DIR / "s01.json").write_text(json.dumps(entry), encoding="utf-8")

    def posts(self):
        return [c for c in FakeIG.calls if c[0] == "POST"]

    def test_publish_flow(self):
        out = igpub.publish_reel("ep/v.mp4", "cap", "ep/c.jpg", "A or B?")
        self.assertEqual(out["media_id"], "media1")
        self.assertEqual(out["permalink"], "https://www.instagram.com/reel/abc/")
        self.assertEqual(out["comment_id"], "comment1")
        paths = [p for _, p, _ in self.posts()]
        self.assertEqual(paths, ["/me/media", "/me/media_publish", "/media1/comments"])
        form = self.posts()[0][2]
        self.assertEqual(form["media_type"], "REELS")
        self.assertEqual(form["video_url"], "https://example.test/media/ep/v.mp4")
        self.assertEqual(form["cover_url"], "https://example.test/media/ep/c.jpg")
        self.assertEqual(self.posts()[1][2]["creation_id"], "container1")

    def test_dry_run_calls_nothing(self):
        out = igpub.publish_reel("ep/v.mp4", "cap", dry_run=True)
        self.assertTrue(out["dry_run"])
        self.assertEqual(FakeIG.calls, [])

    def test_comment_failure_keeps_post(self):
        FakeIG.fail_comment = True
        out = igpub.publish_reel("ep/v.mp4", "cap", first_comment="A or B?")
        self.assertEqual(out["media_id"], "media1")
        self.assertIn("no permission", out["comment_error"])

    def test_png_cover_rejected(self):
        with self.assertRaises(igpub.IGError):
            igpub.publish_reel("ep/v.mp4", "cap", "ep/c.png")

    def test_run_due_publishes_once(self):
        now = dt.datetime.now(dt.timezone.utc)
        self.queue(now + dt.timedelta(minutes=5))
        first = igpub.run_due()
        self.assertEqual(first[0]["status"], "published")
        self.assertTrue(igpub.record_path("s01").exists())
        FakeIG.calls = []
        self.assertEqual(igpub.run_due(), [])
        self.assertEqual(FakeIG.calls, [])

    def test_run_due_skips_future(self):
        self.queue(dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=3))
        self.assertEqual(igpub.run_due(), [])
        self.assertEqual(FakeIG.calls, [])

    def test_run_due_reports_missed(self):
        self.queue(dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=7))
        self.assertEqual(igpub.run_due()[0]["status"], "missed")
        self.assertEqual(self.posts(), [])

    def test_run_due_skips_duplicate(self):
        now = dt.datetime.now(dt.timezone.utc)
        FakeIG.media = [{"id": "old", "caption": "An octopus has 3 hearts",
                         "timestamp": now.strftime("%Y-%m-%dT%H:%M:%S+0000"), "permalink": "p"}]
        self.queue(now - dt.timedelta(minutes=10))
        out = igpub.run_due()
        self.assertEqual(out[0]["status"], "already_posted")
        self.assertEqual(self.posts(), [])

    def test_run_due_dry_run_writes_no_record(self):
        self.queue(dt.datetime.now(dt.timezone.utc))
        out = igpub.run_due(dry_run=True)
        self.assertEqual(out[0]["status"], "dry_run")
        self.assertFalse(igpub.record_path("s01").exists())
        self.assertEqual(FakeIG.calls, [])

    def test_validate(self):
        self.queue(dt.datetime(2026, 12, 22, 10, 0), cover="ep/c.png")
        problems = igpub.validate_entry(igpub.load_queue()[0])
        self.assertIn("publish_at needs a UTC offset, such as +08:00", problems)
        self.assertIn("cover must be a JPEG file", problems)


if __name__ == "__main__":
    unittest.main()
