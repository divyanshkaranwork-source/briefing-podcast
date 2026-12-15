"""Tests for podcast/shorts.py. Run: python -m unittest discover tests"""
import argparse
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "podcast"))
sys.path.insert(0, str(ROOT / "tests"))
import shorts  # noqa: E402
from test_cloud import TelegramServer, git  # noqa: E402

SAMPLE = """Shorts, 2026-12-15

=== 1
Headline: Three holiday ceasefires agreed for Ukraine
Area: Geopolitics
Keywords: candles in the snow
Points:
- Three pauses from 24 December to 8 January
* Russia says all strikes stop
1. Macron wants an armistice
Script:
Ukraine and Russia have agreed to three holiday ceasefires. The pauses cover Christmas
and New Year. Treat them as a test.

=== 2
**Headline:** A cancer vaccine cut relapse by 42%
Category: Research and medical
Narration: A personalised vaccine cut the risk of melanoma coming back. It is early, but promising.

===
Headline: A block with no script is skipped
Area: Space

=== 4
Headline: NASA's Roman telescope sends its first images
Area: Space
Script: Roman's first images are out, and one holds a billion pixels. Rubin opened in Chile too.
"""


class FakeSynth:
    sample_rate = 24000

    def __init__(self):
        self.said = []

    def speak(self, text):
        import numpy as np
        self.said.append(text)
        n = int(self.sample_rate * (0.2 + 0.03 * len(text.split())))
        t = np.arange(n) / self.sample_rate
        return (0.2 * np.sin(2 * np.pi * 220 * t)).astype("float32")


class ParseTest(unittest.TestCase):
    def test_reads_each_story_and_skips_incomplete_ones(self):
        s = shorts.parse_shorts(SAMPLE)
        self.assertEqual([x.number for x in s], [1, 2, 3])
        self.assertEqual(s[0].headline, "Three holiday ceasefires agreed for Ukraine")
        self.assertEqual(s[0].points, ["Three pauses from 24 December to 8 January", "Russia says all strikes stop",
                                       "Macron wants an armistice"])
        self.assertIn("Christmas and New Year.", s[0].script)
        self.assertEqual(s[1].headline, "A cancer vaccine cut relapse by 42%")  # Markdown stripped
        self.assertEqual(s[1].area, "Research and medical")
        self.assertTrue(s[1].script.startswith("A personalised vaccine"))
        self.assertEqual(s[2].headline, "NASA's Roman telescope sends its first images")

    def test_area_picks_a_colour(self):
        s = shorts.parse_shorts(SAMPLE)
        self.assertEqual(s[0].colour, (239, 68, 68))
        self.assertEqual(s[2].colour, (99, 102, 241))
        self.assertEqual(shorts.Story(1, "x", "y" * 50, area="Something else").colour, shorts.DEFAULT_COLOUR)

    def test_title_ends_with_shorts_and_fits(self):
        st = shorts.Story(1, "A" * 120, "words " * 20)
        self.assertLessEqual(len(shorts.youtube_title(st)), 100)
        self.assertEqual(shorts.youtube_title(shorts.Story(1, "Oil jumps", "x" * 50)), "Oil jumps #Shorts")

    def test_description_credits_the_photo_and_the_voice(self):
        st = shorts.parse_shorts(SAMPLE)[0]
        d = shorts.youtube_description(st, "2026-12-15", {"photographer": "Ana Lopez"})
        self.assertIn("15 Dec 2026", d)
        self.assertIn("Photo: Ana Lopez on Pexels.", d)
        self.assertIn("AI voice", d)
        self.assertIn("#Geopolitics", d)

    def test_long_sentences_are_split_for_the_voice(self):
        parts = shorts.sentences("One. Word, " + "word, " * 120 + "end. Two!")
        self.assertTrue(all(len(p) <= 300 for p in parts))
        self.assertEqual(parts[0], "One.")
        self.assertEqual(parts[-1], "Two!")


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@example.com")
        git(self.repo, "config", "user.name", "t")
        (self.repo / "README.md").write_text("x")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "start")

    def tearDown(self):
        shutil.rmtree(self.repo)

    def plan(self, env, batches=5):
        here, saved = os.getcwd(), {k: os.environ.get(k) for k in ("SHORTS_FILE", "BEFORE", "AFTER")}
        try:
            for k in saved:
                os.environ.pop(k, None)
            os.environ.update(env)
            os.chdir(self.repo)
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = shorts.main(["plan", "--batches", str(batches)])
        finally:
            os.chdir(here)
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        return code, dict(line.split("=", 1) for line in buf.getvalue().splitlines() if "=" in line)

    def test_push_picks_the_added_shorts_file_and_ignores_scripts(self):
        before = git(self.repo, "rev-parse", "HEAD")
        (self.repo / "shorts").mkdir()
        (self.repo / "scripts").mkdir()
        (self.repo / "shorts" / "Shorts, 2026-12-15.txt").write_text(SAMPLE)
        (self.repo / "scripts" / "World briefing, 2026-12-15.txt").write_text("x" * 500)
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "add")
        code, out = self.plan({"BEFORE": before, "AFTER": git(self.repo, "rev-parse", "HEAD")})
        self.assertEqual(code, 0)
        self.assertEqual(out["file"], "shorts/Shorts, 2026-12-15.txt")
        self.assertEqual(out["date"], "2026-12-15")
        self.assertEqual(out["count"], "3")
        self.assertEqual(json.loads(out["batches"]), [0, 1, 2])

    def test_nothing_new_does_nothing(self):
        before = git(self.repo, "rev-parse", "HEAD")
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts" / "World briefing, 2026-12-15.txt").write_text("x" * 500)
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "add")
        code, out = self.plan({"BEFORE": before, "AFTER": git(self.repo, "rev-parse", "HEAD")})
        self.assertEqual((code, out["file"], out["batches"]), (0, "", "[]"))

    def test_a_file_with_no_stories_fails(self):
        (self.repo / "shorts").mkdir()
        (self.repo / "shorts" / "Shorts, 2026-12-15.txt").write_text("Shorts\n\nnothing here")
        code, _ = self.plan({"SHORTS_FILE": "shorts/Shorts, 2026-12-15.txt"})
        self.assertEqual(code, 1)


@unittest.skipUnless(shutil.which("ffprobe"), "needs ffmpeg")
class RenderTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.file = self.dir / "Shorts, 2026-12-15.txt"
        self.file.write_text(SAMPLE, encoding="utf-8")
        os.environ["X264_PRESET"] = "ultrafast"
        os.environ.pop("PEXELS_API_KEY", None)

    def tearDown(self):
        os.environ.pop("X264_PRESET", None)
        shutil.rmtree(self.dir)

    def test_batches_make_vertical_videos_with_voice_and_details(self):
        synth = FakeSynth()
        out = self.dir / "out"
        for b in range(2):
            a = argparse.Namespace(
                file=str(self.file), batch=b, batches=2, outdir=str(out), max_stories=15, voice="", speed="")
            self.assertEqual(shorts.cmd_render(a, synth=synth), 0)
        self.assertEqual(sorted(p.name for p in out.glob("*.mp4")), ["short-01.mp4", "short-02.mp4", "short-03.mp4"])
        probe = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(out / "short-01.mp4")],
            capture_output=True, text=True, check=True).stdout)
        v = next(s for s in probe["streams"] if s["codec_type"] == "video")
        self.assertEqual((v["width"], v["height"], v["pix_fmt"]), (1080, 1920, "yuv420p"))
        self.assertTrue(any(s["codec_type"] == "audio" for s in probe["streams"]))
        meta = json.loads((out / "short-01.json").read_text())
        self.assertAlmostEqual(float(probe["format"]["duration"]), meta["seconds"], delta=0.3)
        self.assertLess(meta["seconds"], 180)
        self.assertEqual(meta["title"], "Three holiday ceasefires agreed for Ukraine #Shorts")
        # every sentence was spoken once
        self.assertEqual(len([x for x in synth.said if "ceasefires" in x]), 1)

    def test_word_times_follow_the_voice(self):
        st = shorts.parse_shorts(SAMPLE)[0]
        samples, words = shorts.narrate(st, FakeSynth())
        self.assertEqual(len(words), len(st.script.split()))
        starts = [s for _, s, _ in words]
        self.assertEqual(starts, sorted(starts))
        self.assertLessEqual(words[-1][2], len(samples) / shorts.SAMPLE_RATE)


class FakeYouTube:
    """Google's token endpoint and YouTube uploads, one session per video."""

    def __init__(self, limit_after=None):
        self.uploads = []
        self.limit_after = limit_after
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def _send(self, code, body=b"", headers=()):
                self.send_response(code)
                for k, v in headers:
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path.startswith("/token"):
                    return self._send(200, json.dumps({"access_token": "acc-1"}).encode())
                if outer.limit_after is not None and len(outer.uploads) >= outer.limit_after:
                    err = {"error": {"code": 400, "message": "The user has exceeded the number of videos they may upload.",
                                     "errors": [{"reason": "uploadLimitExceeded"}]}}
                    return self._send(400, json.dumps(err).encode())
                outer.uploads.append({"meta": json.loads(body), "bytes": 0})
                self._send(200, headers=[("Location", f"{outer.url}/session/{len(outer.uploads)}")])

            def do_PUT(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                n = int(self.path.rsplit("/", 1)[1])
                outer.uploads[n - 1]["bytes"] += len(body)
                self._send(201, json.dumps({"id": f"vid{n}"}).encode())

            def log_message(self, *a):
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self):
        self.httpd.shutdown()


class UploadTest(unittest.TestCase):
    KEYS = ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN", "YOUTUBE_TOKEN_URL",
            "YOUTUBE_UPLOAD_URL", "YOUTUBE_PRIVACY", "SHORTS_SPACING_MINUTES", "TELEGRAM_API",
            "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.saved = {k: os.environ.get(k) for k in self.KEYS}
        for k in self.KEYS:
            os.environ.pop(k, None)
        os.environ.update({"YOUTUBE_CLIENT_ID": "cid", "YOUTUBE_CLIENT_SECRET": "cs", "YOUTUBE_REFRESH_TOKEN": "rt"})
        for n in (1, 2, 3):
            (self.dir / f"short-{n:02d}.mp4").write_bytes(os.urandom(5000))
            (self.dir / f"short-{n:02d}.json").write_text(json.dumps(
                {"number": n, "title": f"Story {n} #Shorts", "description": "d", "area": "Space", "seconds": 40}))
        self.yt = None
        self.tg = TelegramServer([])
        os.environ.update({"TELEGRAM_API": self.tg.url, "TELEGRAM_BOT_TOKEN": "1:x", "TELEGRAM_CHAT_ID": "42"})

    def tearDown(self):
        if self.yt:
            self.yt.close()
        self.tg.close()
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.dir)

    def upload(self, yt):
        self.yt = yt
        os.environ["YOUTUBE_TOKEN_URL"] = yt.url + "/token"
        os.environ["YOUTUBE_UPLOAD_URL"] = yt.url + "/upload"
        return shorts.main(["upload", "--dir", str(self.dir)])

    def telegram_text(self):
        from urllib.parse import parse_qs
        path, ctype, body = self.tg.requests[-1]
        self.assertTrue(path.endswith("/sendMessage"))
        return body.decode()

    def test_uploads_in_story_order_and_sends_the_links(self):
        os.environ["YOUTUBE_PRIVACY"] = "public"
        self.assertEqual(self.upload(FakeYouTube()), 0)
        titles = [u["meta"]["snippet"]["title"] for u in self.yt.uploads]
        self.assertEqual(titles, ["Story 1 #Shorts", "Story 2 #Shorts", "Story 3 #Shorts"])
        st = self.yt.uploads[0]["meta"]["status"]
        self.assertEqual((st["privacyStatus"], st["containsSyntheticMedia"], st["selfDeclaredMadeForKids"]),
                         ("public", True, False))
        self.assertTrue(all(u["bytes"] == 5000 for u in self.yt.uploads))
        text = self.telegram_text()
        self.assertIn("Today's 3 shorts are on YouTube (public)", text)
        self.assertIn("https://youtube.com/shorts/vid3", text)

    def test_spacing_schedules_all_but_the_first(self):
        os.environ.update({"YOUTUBE_PRIVACY": "public", "SHORTS_SPACING_MINUTES": "30"})
        self.upload(FakeYouTube())
        st = [u["meta"]["status"] for u in self.yt.uploads]
        self.assertEqual(st[0]["privacyStatus"], "public")
        self.assertNotIn("publishAt", st[0])
        self.assertEqual((st[1]["privacyStatus"], st[2]["privacyStatus"]), ("private", "private"))
        self.assertLess(st[1]["publishAt"], st[2]["publishAt"])

    def test_daily_limit_stops_cleanly_and_says_how_many_waited(self):
        self.assertEqual(self.upload(FakeYouTube(limit_after=2)), 0)
        self.assertEqual(len(self.yt.uploads), 2)
        text = self.telegram_text()
        self.assertIn("Today's 2 shorts", text)
        self.assertIn("daily limit stopped the rest (1 not uploaded)", text)

    def test_default_is_unlisted_and_not_set_up_does_nothing(self):
        self.upload(FakeYouTube())
        self.assertEqual(self.yt.uploads[0]["meta"]["status"]["privacyStatus"], "unlisted")
        os.environ.pop("YOUTUBE_REFRESH_TOKEN")
        self.assertEqual(shorts.main(["upload", "--dir", str(self.dir)]), 0)
        self.assertEqual(len(self.yt.uploads), 3)


if __name__ == "__main__":
    unittest.main()
