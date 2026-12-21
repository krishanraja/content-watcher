import json
import os
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from content_watcher.config import Config
from content_watcher.fetch import apify, base, fetch, free_sites, gallerydl, instagram_embed, instaloader_fetch, linkedin_page, tiktok_page, web_page, youtube_extra, ytdlp
from content_watcher.fetch.base import FetchFailed
from tests.cw_helpers import FIXTURES, FakeOpener, fake_tool, load, with_path


class ClassifyTests(unittest.TestCase):
    def test_tool_errors_map_to_the_card_classes(self):
        cases = {
            "ERROR: [Instagram] DAbC: Instagram sent an empty media response. Use --cookies": "blocked",
            "ERROR: [Instagram] x: You have exceeded the rate-limit for accessing posts anonymously. Use --cookies": "blocked",
            "ERROR: [Instagram] x: Restricted Video: You must be 18 years old": "login_wall",
            "ERROR: [TikTok] 1: Video not available, status code 10204": "blocked",
            "ERROR: [TikTok] 1: Video not available, status code 10216": "not_found",
            "ERROR: unable to download video data: HTTP Error 403: Forbidden": "blocked",
            "ERROR: HTTP Error 429: Too Many Requests": "blocked",
            "ERROR: [youtube] x: Sign in to confirm you're not a bot": "blocked",
            "ERROR: [youtube] x: Private video. Sign in if you've been granted access": "login_wall",
            "ERROR: File is larger than max-filesize (2.1GiB > 1.5GiB)": "too_big",
            "ERROR: The read operation timed out": "timeout",
            "ERROR: something nobody has seen": "other",
        }
        for text, expected in cases.items():
            self.assertEqual(base.classify(text)[0], expected, text)


class ParserTests(unittest.TestCase):
    def test_ytdlp_info_json(self):
        post = ytdlp.post_from_info(load("ytdlp_instagram.info.json"), "instagram", "https://www.instagram.com/reel/DAbCdEfGhIj/")
        self.assertEqual(post.author, "studio.example")
        self.assertEqual(post.posted_at, "2025-10-23T16:00:00+00:00")
        self.assertEqual(post.counts, {"views": 120345, "likes": 4210, "comments": 88})
        tiktok = ytdlp.post_from_info(load("ytdlp_tiktok.info.json"), "tiktok", "u")
        self.assertEqual(tiktok.author, "maker.example")
        self.assertEqual(tiktok.counts["shares"], 450)

    def test_ytdlp_multi_audio_track_format_list(self):
        info = load("ytdlp_youtube_dubbed.info.json")
        self.assertEqual(ytdlp.original_language(info), "en")
        self.assertEqual(ytdlp.original_audio_id(info), "251-2")
        self.assertTrue(ytdlp.chose_dub(info))
        info["requested_formats"] = [info["formats"][0], info["formats"][5]]
        self.assertFalse(ytdlp.chose_dub(info))
        single = {"formats": [f for f in info["formats"] if f.get("language") in (None, "en", "en-US")], "language": "en"}
        self.assertIsNone(ytdlp.original_audio_id(single))
        self.assertIn("ba[format_note*=original]", ytdlp.QUALITY.split("/")[0])

    def test_caption_choice_follows_the_spoken_language(self):
        names = [Path(f"youtube_x.{lang}.vtt") for lang in ("ar-orig", "de-orig", "en-orig", "es-orig")]
        self.assertEqual(ytdlp.pick_captions(names, "en").name, "youtube_x.en-orig.vtt")
        self.assertIsNone(ytdlp.pick_captions(names, None))
        self.assertIsNone(ytdlp.pick_captions([Path("youtube_x.ar-orig.vtt")], "en"))
        self.assertEqual(ytdlp.pick_captions([Path("t.en.vtt"), Path("t.de-orig.vtt")], None).name, "t.de-orig.vtt")
        self.assertEqual(ytdlp.pick_captions([Path("t.fr.vtt"), Path("t.en.vtt")], None).name, "t.en.vtt")
        self.assertIsNone(ytdlp.pick_captions([], "en"))

    def test_gallerydl_metadata(self):
        post = gallerydl.post_from_metadata(load("gallerydl_instagram_meta.json"), "instagram", "u")
        self.assertEqual((post.post_id, post.author), ("CxYzSide01", "carousel.example"))
        self.assertEqual(post.posted_at, "2026-10-20T09:00:00+00:00")

    def test_tiktok_page_video_and_photo(self):
        meta, media, music = tiktok_page.parts(tiktok_page.item_struct((FIXTURES / "tiktok_video_page.html").read_text()))
        self.assertEqual(meta["author"], "editor.example")
        self.assertEqual(media, [("https://v16-webapp.tiktok.example/video/abc.mp4?expire=1", ".mp4")])
        self.assertIsNone(music)
        meta, media, music = tiktok_page.parts(tiktok_page.item_struct((FIXTURES / "tiktok_photo_page.html").read_text()))
        self.assertEqual([url for url, _ in media][0], "https://p16.tiktok.example/img/1.jpeg?x=1")
        self.assertEqual(len(media), 3)
        self.assertEqual(meta["counts"]["likes"], 200)
        self.assertTrue(music.endswith(".mp3"))

    def test_tiktok_page_failures(self):
        with self.assertRaises(FetchFailed) as removed:
            tiktok_page.item_struct((FIXTURES / "tiktok_removed_page.html").read_text())
        self.assertEqual(removed.exception.status_class, "not_found")
        with self.assertRaises(FetchFailed) as ip:
            tiktok_page.item_struct((FIXTURES / "tiktok_ipblocked_page.html").read_text())
        self.assertEqual((ip.exception.status_class, ip.exception.detail), ("blocked", "ip_blocked"))
        with self.assertRaises(FetchFailed) as challenge:
            tiktok_page.item_struct((FIXTURES / "tiktok_challenge_page.html").read_text())
        self.assertEqual(challenge.exception.status_class, "blocked")

    def test_apify_instagram_items_keep_post_order(self):
        meta, media = apify.instagram_parts(load("apify_instagram_sidecar.json")[0])
        self.assertEqual(meta["author"], "carousel.example")
        self.assertEqual([ext for _, ext in media], [".jpg", ".mp4", ".jpg"])
        self.assertIn("s2.mp4", media[1][0])
        meta, media = apify.instagram_parts(load("apify_instagram_reel.json")[0])
        self.assertEqual(media[0][0], "https://scontent.cdninstagram.example/r.mp4")  # the CDN file, no paid stored copy
        with self.assertRaises(FetchFailed) as wrong:
            apify.instagram_parts(load("apify_instagram_reel.json")[0], expected_id="SomethingElse")
        self.assertEqual(wrong.exception.detail, "apify_wrong_item")
        with self.assertRaises(FetchFailed) as blocked:
            apify.instagram_parts({"requestErrorMessages": ["Error: BLOCKED"]})
        self.assertEqual(blocked.exception.status_class, "blocked")
        self.assertNotIn("comments", meta["counts"])  # -1 means hidden, not a count
        with self.assertRaises(FetchFailed) as missing:
            apify.instagram_parts(load("apify_instagram_missing.json")[0])
        self.assertEqual(missing.exception.status_class, "not_found")

    def test_apify_tiktok_items(self):
        meta, media, subtitle, music = apify.tiktok_parts(load("apify_tiktok_slideshow.json")[0])
        self.assertEqual(len(media), 2)
        self.assertIsNotNone(music)
        meta, media, subtitle, music = apify.tiktok_parts(load("apify_tiktok_video.json")[0])
        self.assertIn("video.mp4", media[0][0])
        self.assertEqual(subtitle, "https://api.apify.example/sub.vtt")
        self.assertIsNone(music)

    def test_linkedin_public_page(self):
        found = linkedin_page.parse_page((FIXTURES / "linkedin_post.html").read_text())
        self.assertEqual(found["author"], "Pat Example")
        self.assertEqual(found["text"], "Most decks fail on slide one.")  # the commentary element comes first
        self.assertEqual(len(found["images"]), 1)  # one picture, at its largest size
        self.assertIn("feedshare-shrink_1280", found["images"][0])
        self.assertEqual(found["shape"], "image")
        video = linkedin_page.parse_page((FIXTURES / "linkedin_video_post.html").read_text())
        self.assertEqual(video["author"], "Maker Co")  # a VideoObject's author is its creator
        self.assertEqual(video["posted_at"], "2026-10-18T09:00:00.000Z")  # and its date is uploadDate
        self.assertTrue(video["video"].endswith("mp4-720p?e=2147483647"))  # the largest rendition
        self.assertEqual(video["text"], "The cloud, explained.\nNo jargon.")
        self.assertEqual(video["caption_url"], "https://dms.licdn.example/captions/X.vtt")
        self.assertEqual(video["counts"], {"likes": 120, "comments": 7})
        self.assertEqual(video["shape"], "video")
        with self.assertRaises(FetchFailed) as nobody:
            linkedin_page.parse_page('<html><head><meta property="og:description" content="Sign up"></head></html>')
        self.assertIn(nobody.exception.status_class, ("login_wall", "other"))  # never filed as the post
        with self.assertRaises(FetchFailed) as wall:
            linkedin_page.parse_page((FIXTURES / "linkedin_authwall.html").read_text())
        self.assertEqual(wall.exception.status_class, "login_wall")
        with self.assertRaises(FetchFailed):
            linkedin_page.parse_page("<html></html>", "https://www.linkedin.com/authwall?trk=x")


class FreeSiteTests(unittest.TestCase):
    def test_tikwm_real_response(self):
        meta, media, music = free_sites.tikwm_parts(load("tikwm_video.json"))
        self.assertEqual((meta["post_id"], meta["author"]), ("6718335390845095173", "scout2015"))
        self.assertTrue(meta["caption"].startswith("Scramble up ur name"))
        self.assertEqual(len(media), 1)
        self.assertEqual(media[0][1], ".mp4")
        self.assertIsNone(music)  # a video carries its own sound
        self.assertEqual(meta["posted_at"][:10], "2019-07-27")
        with self.assertRaises(FetchFailed):
            free_sites.tikwm_parts({"code": -1, "msg": "Url parsing is failed! Please check url."})

    def test_tikwm_photo_post(self):
        meta, media, music = free_sites.tikwm_parts({"code": 0, "data": {"id": "1", "images": ["https://p.example/1.jpg", "https://p.example/2.jpg"],
                                                                         "music": "/music/x.mp3", "author": {"unique_id": "a"}}})
        self.assertEqual([ext for _, ext in media], [".jpg", ".jpg"])
        self.assertEqual(music, "https://www.tikwm.com/music/x.mp3")

    def test_tikmate_real_lookup(self):
        meta, video = free_sites.tikmate_parts(load("tikmate_lookup.json"))
        self.assertEqual((meta["post_id"], meta["author"], meta["posted_at"]), ("6718335390845095173", "scout2015", "2019-07-27"))
        self.assertTrue(video.startswith("https://tikmate.app/download/"))
        self.assertEqual(meta["counts"]["likes"], 35200)

    def test_cobalt_answers(self):
        self.assertEqual(free_sites.cobalt_parts({"status": "tunnel", "url": "http://localhost:9000/tunnel?x", "filename": "a.mp4"}),
                         [("http://localhost:9000/tunnel?x", ".mp4")])
        picker = free_sites.cobalt_parts({"status": "picker", "picker": [{"type": "photo", "url": "u1"}, {"type": "video", "url": "u2"}]})
        self.assertEqual(picker, [("u1", ".jpg"), ("u2", ".mp4")])
        for code, expected in (("error.api.content.post.private", "login_wall"), ("error.api.content.video.unavailable", "not_found"),
                               ("error.api.fetch.rate", "blocked"), ("error.api.content.too_long", "too_big")):
            with self.assertRaises(FetchFailed) as failure:
                free_sites.cobalt_parts({"status": "error", "error": {"code": code}})
            self.assertEqual(failure.exception.status_class, expected, code)

    def test_cobalt_probe_fetches_a_file(self):
        info = b'{"cobalt": {"version": "11.5", "services": ["tiktok", "youtube"]}}'
        answer = b'{"status": "tunnel", "url": "http://localhost:9000/tunnel?id=1", "filename": "t.mp4"}'
        opener = FakeOpener({"http://localhost:9000/tunnel": b"x" * 70000,
                             "http://localhost:9000/": lambda request: answer if request.data else info})
        detail = free_sites.cobalt_probe("http://localhost:9000", opener=opener)
        self.assertEqual(detail, "cobalt 11.5: fetched a public TikTok (tunnel, 64 KB read)")
        sent = json.loads(opener.calls[1][1])
        self.assertEqual((sent["url"], sent["localProcessing"]), (free_sites.COBALT_PROBE_URL, "disabled"))
        self.assertIsNone(opener.calls[0][1])  # GET / first: the one route cobalt does not rate-limit

    def test_cobalt_probe_names_each_miss(self):
        info = b'{"cobalt": {"version": "11.5", "services": ["tiktok"]}}'
        cases = (
            ({"http://localhost:9000/": lambda r: b'{"status": "error", "error": {"code": "error.api.fetch.rate"}}' if r.data else info},
             "blocked", "cobalt_rate"),
            ({"http://localhost:9000/tunnel": b"",
              "http://localhost:9000/": lambda r: b'{"status": "tunnel", "url": "http://localhost:9000/tunnel?id=1"}' if r.data else info},
             "other", "cobalt_file_empty"),
            ({"http://localhost:9000/": lambda r: b'{"status": "local-processing", "tunnel": ["a"]}' if r.data else info},
             "other", "cobalt_no_media"),
            ({"http://localhost:9000/": b'{"cobalt": {"version": "11.5", "services": ["youtube"]}}'}, "other", "cobalt_tiktok_disabled"),
            ({"http://localhost:9000/": 403}, "blocked", "cobalt_refused"),
        )
        for routes, status_class, detail in cases:
            with self.assertRaises(FetchFailed) as failure:
                free_sites.cobalt_probe("http://localhost:9000", opener=FakeOpener(routes))
            self.assertEqual((failure.exception.status_class, failure.exception.detail), (status_class, detail))

    def test_doctor_cobalt_row(self):
        from content_watcher import doctor

        def row(config):
            return next(r for r in doctor.checks(config) if r["check"] == "cobalt")

        with mock.patch.object(free_sites, "cobalt_probe", return_value="cobalt 11.5: fetched a public TikTok (tunnel, 64 KB read)"):
            ok = row(Config(cobalt_url="http://localhost:9000"))
        self.assertTrue(ok["ok"])
        self.assertIn("fetched a public TikTok", ok["detail"])
        for missed, expected in ((FetchFailed("other", "cobalt_unreachable"), "is Docker running?"),
                                 (FetchFailed("blocked", "cobalt_rate"), "could not fetch a public TikTok: blocked (cobalt_rate)")):
            with mock.patch.object(free_sites, "cobalt_probe", side_effect=missed):
                failed = row(Config(cobalt_url="http://localhost:9000"))
            self.assertFalse(failed["ok"])
            self.assertIn(expected, failed["detail"])
        self.assertIn("not set up", row(Config(cobalt_url=""))["detail"])

    def test_doctor_gallerydl_wants_the_tiktok_fix(self):
        from content_watcher import doctor, tools

        def row(found):
            real = tools.tool_version
            with mock.patch.object(tools, "tool_version", side_effect=lambda name: found if name == "gallery-dl" else real(name)), \
                 mock.patch.object(free_sites, "cobalt_probe", return_value="ok"):
                return next(r for r in doctor.checks(Config()) if r["check"] == "gallery-dl")

        self.assertEqual((row("1.32.19")["ok"], row("1.32.19")["detail"]), (True, "1.32.19"))
        old = row("1.32.17")
        self.assertFalse(old["ok"])
        self.assertIn("1.32.18", old["detail"])

    def test_cobalt_asks_for_720p(self):
        opener = FakeOpener({"http://localhost:9000/": b'{"status": "redirect", "url": "https://cdn.example/v.mp4", "filename": "v.mp4"}',
                             "https://cdn.example/v.mp4": b"video"})
        with tempfile.TemporaryDirectory() as tmp:
            post = free_sites.cobalt("https://youtu.be/dQw4w9WgXcQ", "youtube", "dQw4w9WgXcQ", Path(tmp), "http://localhost:9000", opener=opener)
            self.assertEqual(post.media[0].read_bytes(), b"video")
        self.assertEqual(json.loads(opener.calls[0][1])["videoQuality"], "720")

    def test_linkedin_actor_items(self):
        harvest = apify.linkedin_parts({"content": "Decks fail on slide one.", "author": {"name": "Pat"}, "postedAt": {"date": "2026-10-19"},
                                        "postImages": [{"url": "https://media.example/1.jpg"}], "engagement": {"likes": 5, "comments": 1},
                                        "document": {"transcribedDocumentUrl": "https://media.example/doc.pdf"}})
        self.assertEqual((harvest["author"], harvest["posted_at"], harvest["pdf"]), ("Pat", "2026-10-19", "https://media.example/doc.pdf"))
        supreme = apify.linkedin_parts({"text": "Watch this", "author": {"name": "Maker"}, "postedAtISO": "2026-10-18T09:00:00Z",
                                        "linkedinVideo": {"videoPlayMetadata": {"progressiveStreams": [
                                            {"height": 1080, "streamingLocations": [{"url": "https://v.example/1080.mp4"}]},
                                            {"height": 720, "streamingLocations": [{"url": "https://v.example/720.mp4"}]}]}}})
        self.assertEqual(supreme["video"], "https://v.example/720.mp4")  # 720p is enough
        with self.assertRaises(FetchFailed):
            apify.linkedin_parts({"text": "  "})

    def test_instaloader_metadata(self):
        from content_watcher.fetch.instaloader_fetch import post_from_json
        got = post_from_json({"node": {"shortcode": "DAbC", "owner": {"username": "studio.example"}, "taken_at_timestamp": 1761235200,
                                       "edge_media_to_caption": {"edges": [{"node": {"text": "Three edits"}}]},
                                       "edge_media_preview_like": {"count": 42}, "video_view_count": 900}}, "u")
        self.assertEqual((got.post_id, got.author, got.caption, got.counts), ("DAbC", "studio.example", "Three edits", {"likes": 42, "views": 900}))


def fake_download(url, target, **kwargs):
    target.write_bytes(b"x")
    return target


class InstagramEmbedTests(unittest.TestCase):
    """The embed pages' own data, recorded live on 2026-10-24 (trimmed to the fields read)."""

    def read(self, name):
        return instagram_embed.parts(instagram_embed.media_data((FIXTURES / name).read_text()))

    def test_a_reel(self):
        meta, files = self.read("ig_embed_video.html")
        self.assertEqual((meta["post_id"], meta["author"]), ("Cop84x6u7CP", "enbiggen"))
        self.assertEqual([ext for _, ext in files], [".mp4"])
        self.assertIn("Indiana Jones", meta["caption"])
        self.assertGreater(meta["counts"]["views"], 0)

    def test_a_carousel_keeps_its_slides_in_order(self):
        meta, files = self.read("ig_embed_sidecar.html")
        self.assertEqual(meta["author"], "instagram")
        self.assertEqual([ext for _, ext in files], [".mp4", ".mp4", ".mp4"])  # three slides, no cover pictures

    def test_licensed_music_fails_on_to_the_next_step(self):
        with self.assertRaises(FetchFailed) as failure:
            self.read("ig_embed_licensed.html")
        self.assertEqual(failure.exception.detail, "ig_licensed_audio")

    def test_a_page_without_the_data(self):
        self.assertIsNone(instagram_embed.media_data("<html>no data</html>"))

    def test_downloads_every_file_with_platform_names(self):
        page = (FIXTURES / "ig_embed_sidecar.html").read_text()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(instagram_embed, "_plain", return_value=page), \
                mock.patch.object(instagram_embed, "download", side_effect=fake_download):
            post = instagram_embed.fetch("https://www.instagram.com/p/BQ0eAlwhDrw/", "BQ0eAlwhDrw", Path(tmp))
        self.assertEqual([p.name for p in post.media],
                         ["instagram_BQ0eAlwhDrw_01.mp4", "instagram_BQ0eAlwhDrw_02.mp4", "instagram_BQ0eAlwhDrw_03.mp4"])
        self.assertEqual((post.shape, post.method), ("carousel", "instagram_embed"))

    def test_cover_only_still_makes_a_card(self):
        page = (FIXTURES / "ig_embed_licensed.html").read_text()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(instagram_embed, "_plain", return_value=page), \
                mock.patch.object(instagram_embed, "download", side_effect=fake_download):
            post = instagram_embed.cover_only("https://www.instagram.com/reel/CDUMkliABpa/", "CDUMkliABpa", Path(tmp))
        self.assertEqual(post.media[0].name, "instagram_CDUMkliABpa_cover.jpg")
        self.assertEqual(post.author, "clippedinandfree")
        self.assertIn("could not be downloaded", post.caption)


class DownloadTests(unittest.TestCase):
    """base.download against a real socket that breaks its promise."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.target = Path(self.temp.name) / "clip.mp4"

    def tearDown(self):
        self.temp.cleanup()

    def answer(self, reply: bytes, *, reset: bool = False):
        listener = socket.create_server(("127.0.0.1", 0))

        def serve():
            connection, _ = listener.accept()
            connection.recv(65536)
            connection.sendall(reply)
            if reset:  # close with a reset, never a clean end
                connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            connection.close()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        self.addCleanup(listener.close)
        self.addCleanup(thread.join, 5)
        return f"http://127.0.0.1:{listener.getsockname()[1]}/clip.mp4"

    def test_a_whole_file_is_kept(self):
        url = self.answer(b"HTTP/1.0 200 OK\r\nContent-Length: 5\r\n\r\nvideo")
        self.assertEqual(base.download(url, self.target).read_bytes(), b"video")

    def test_a_cut_off_file_is_never_taken_for_a_whole_one(self):
        url = self.answer(b"HTTP/1.0 200 OK\r\nContent-Length: 1000000\r\n\r\n" + b"x" * 1000)
        with self.assertRaises(FetchFailed) as caught:
            base.download(url, self.target)
        self.assertEqual(caught.exception.detail, "media_cut_short")
        self.assertEqual(list(self.target.parent.iterdir()), [])

    def test_a_dropped_connection_is_a_failed_fetch(self):
        for reply, reset in ((b"", True), (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n400\r\nhalf", False)):
            with self.assertRaises(FetchFailed) as caught:
                base.download(self.answer(reply, reset=reset), self.target)
            self.assertEqual(caught.exception.status_class, "other")
            self.assertEqual(list(self.target.parent.iterdir()), [])


class ToolRunTests(unittest.TestCase):
    """The yt-dlp and gallery-dl wrappers against fake programs that write what the real ones write."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.folder = self.root / "out"
        self.folder.mkdir()
        # Use the stand-in programs on PATH instead of the installed modules.
        self.modules = mock.patch.dict(base.MODULES, clear=True)
        self.modules.start()
        self.addCleanup(self.modules.stop)

    def tearDown(self):
        self.temp.cleanup()

    def test_ytdlp_writes_video_info_and_subtitles(self):
        fake_tool(self.bin, "yt-dlp", f"""
out = args[args.index('-o') + 1]
info = json.loads(pathlib.Path({str(FIXTURES / 'ytdlp_tiktok.info.json')!r}).read_text())
base = out.replace('%(id)s', info['id']).rsplit('.', 1)[0]
pathlib.Path(base + '.info.json').write_text(json.dumps(info))
pathlib.Path(base + '.mp4').write_bytes(b'video')
pathlib.Path(base + '.en.vtt').write_text('WEBVTT')
assert '--write-subs' in args
""")
        with mock.patch.dict(os.environ, with_path(self.bin)):
            post = ytdlp.fetch("https://www.tiktok.com/@maker.example/video/7430000000000000001", "tiktok",
                               self.folder, captions="all")
        self.assertEqual(post.media[0].name, "tiktok_7430000000000000001.mp4")
        self.assertEqual(post.captions_file.name, "tiktok_7430000000000000001.en.vtt")
        self.assertEqual(post.method, "ytdlp")
        self.assertFalse(list(self.folder.glob("*.info.json")))

    def test_ytdlp_failure_is_classified(self):
        fake_tool(self.bin, "yt-dlp", "print('ERROR: [Instagram] x: Instagram sent an empty media response', file=sys.stderr); sys.exit(1)")
        with mock.patch.dict(os.environ, with_path(self.bin)), self.assertRaises(FetchFailed) as failure:
            ytdlp.fetch("https://www.instagram.com/reel/x/", "instagram", self.folder)
        self.assertEqual((failure.exception.status_class, failure.exception.detail), ("blocked", "empty_media_response"))

    def test_ytdlp_carousel_keeps_every_slide_in_order(self):
        fake_tool(self.bin, "yt-dlp", """
out = args[args.index('-o') + 1]
assert '--ignore-no-formats-error' in args and '--write-thumbnail' in args and '--no-playlist' not in args
folder = pathlib.Path(out).parent
(folder / 'CxYz_01.jpg').write_bytes(b'one')
(folder / 'CxYz_02.mp4').write_bytes(b'two')
(folder / 'CxYz_02.jpg').write_bytes(b'thumb of two')
(folder / 'CxYz_03.webp').write_bytes(b'three')
(folder / 'CxYz.info.json').write_text(json.dumps({'_type': 'playlist', 'id': 'CxYz', 'playlist_count': 3, 'channel': 'carousel.example', 'description': 'Five ways'}))
""")
        with mock.patch.dict(os.environ, with_path(self.bin)):
            post = ytdlp.fetch_carousel("https://www.instagram.com/p/CxYz/", "instagram", self.folder)
        self.assertEqual([p.name for p in post.media], ["CxYz_01.jpg", "CxYz_02.mp4", "CxYz_03.webp"])
        self.assertEqual(post.shape, "carousel")
        self.assertEqual(post.author, "carousel.example")

    def test_ytdlp_carousel_missing_a_slide_fails_on(self):
        fake_tool(self.bin, "yt-dlp", """
folder = pathlib.Path(args[args.index('-o') + 1]).parent
(folder / 'CxYz_01.jpg').write_bytes(b'one')
(folder / 'CxYz.info.json').write_text(json.dumps({'_type': 'playlist', 'id': 'CxYz', 'playlist_count': 3}))
""")
        with mock.patch.dict(os.environ, with_path(self.bin)), self.assertRaises(FetchFailed) as failure:
            ytdlp.fetch_carousel("https://www.instagram.com/p/CxYz/", "instagram", self.folder)
        self.assertEqual(failure.exception.detail, "ig_missing_slides")

    def test_youtube_asks_for_the_spoken_language_never_a_translation(self):
        fake_tool(self.bin, "yt-dlp", """
assert args[args.index('--sub-langs') + 1] == '.*-orig', args
base = args[args.index('-o') + 1].replace('%(id)s', 'dQw4w9WgXcQ').rsplit('.', 1)[0]
pathlib.Path(base + '.mp4').write_bytes(b'v')
pathlib.Path(base + '.en.vtt').write_text('WEBVTT')
pathlib.Path(base + '.de-orig.vtt').write_text('WEBVTT')
pathlib.Path(base + '.info.json').write_text(json.dumps({'id': 'dQw4w9WgXcQ', 'channel': 'C'}))
""")
        with mock.patch.dict(os.environ, with_path(self.bin)):
            post = ytdlp.fetch("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube", self.folder, captions="youtube")
        self.assertTrue(post.captions_file.name.endswith(".de-orig.vtt"))

    def test_youtube_auto_dub_captions_never_win_by_name(self):
        # 31 October 2026: every dub's machine captions are "<lang>-orig", and ar-orig sorted before en-orig.
        fake_tool(self.bin, "yt-dlp", f"""
info = json.loads(pathlib.Path({str(FIXTURES / 'ytdlp_youtube_dubbed.info.json')!r}).read_text())
info['requested_formats'] = [info['formats'][0], info['formats'][5]]
base = args[args.index('-o') + 1].replace('%(id)s', info['id']).rsplit('.', 1)[0]
pathlib.Path(base + '.mp4').write_bytes(b'v')
for lang in ('ar', 'de', 'en', 'es', 'hi'):
    pathlib.Path(base + f'.{{lang}}-orig.vtt').write_text('WEBVTT')
pathlib.Path(base + '.info.json').write_text(json.dumps(info))
""")
        with mock.patch.dict(os.environ, with_path(self.bin)):
            post = ytdlp.fetch("https://www.youtube.com/shorts/wh3D5Zx6Prg", "youtube", self.folder, captions="youtube")
        self.assertTrue(post.captions_file.name.endswith(".en-orig.vtt"), post.captions_file.name)

    def test_youtube_dub_chosen_fetches_again_with_the_original_track(self):
        calls = self.root / "calls.txt"
        fake_tool(self.bin, "yt-dlp", f"""
info = json.loads(pathlib.Path({str(FIXTURES / 'ytdlp_youtube_dubbed.info.json')!r}).read_text())
spec = args[args.index('-f') + 1]
with open({str(calls)!r}, 'a') as log:
    log.write(spec + '\\n')
if '251-2' in spec:
    info['requested_formats'] = [info['formats'][0], info['formats'][5]]
base = args[args.index('-o') + 1].replace('%(id)s', info['id']).rsplit('.', 1)[0]
pathlib.Path(base + '.mp4').write_bytes(b'v')
pathlib.Path(base + '.info.json').write_text(json.dumps(info))
""")
        with mock.patch.dict(os.environ, with_path(self.bin)):
            post = ytdlp.fetch("https://www.youtube.com/shorts/wh3D5Zx6Prg", "youtube", self.folder, captions="youtube")
        specs = calls.read_text().splitlines()
        self.assertEqual(len(specs), 2)
        self.assertIn("format_note*=original", specs[0])
        self.assertEqual(specs[1], "bv*[height<=720]+251-2/bv*+251-2")
        self.assertEqual(post.media[0].suffix, ".mp4")

    def test_youtube_only_dubs_left_fails_on_to_the_next_method(self):
        fake_tool(self.bin, "yt-dlp", f"""
info = json.loads(pathlib.Path({str(FIXTURES / 'ytdlp_youtube_dubbed.info.json')!r}).read_text())
base = args[args.index('-o') + 1].replace('%(id)s', info['id']).rsplit('.', 1)[0]
pathlib.Path(base + '.mp4').write_bytes(b'v')
pathlib.Path(base + '.info.json').write_text(json.dumps(info))
""")
        with mock.patch.dict(os.environ, with_path(self.bin)), self.assertRaises(FetchFailed) as failure:
            ytdlp.fetch("https://www.youtube.com/shorts/wh3D5Zx6Prg", "youtube", self.folder, captions="youtube")
        self.assertEqual(failure.exception.detail, "dubbed_audio_only")

    def test_gallerydl_slides_in_order_with_sound(self):
        fake_tool(self.bin, "gallery-dl", """
out = pathlib.Path(args[args.index('-D') + 1])
for n in (2, 1, 3):
    (out / f'{n:03}.jpg').write_bytes(b'img%d' % n)
(out / '004.mp3').write_bytes(b'sound')
(out / '001.jpg.json').write_text(json.dumps({'id': '7430000000000000003', 'desc': '5 slides', 'author': {'uniqueId': 'slides.example'}, 'createTime': 1761062400}))
""")
        with mock.patch.dict(os.environ, with_path(self.bin)):
            post = gallerydl.fetch("https://www.tiktok.com/@slides.example/photo/7430000000000000003", "tiktok", self.folder)
        self.assertEqual([p.name for p in post.media], ["001.jpg", "002.jpg", "003.jpg"])
        self.assertEqual(post.audio.name, "004.mp3")
        self.assertEqual(post.author, "slides.example")
        self.assertEqual(post.infer_shape(), "carousel")


class ApifyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = mock.patch.dict(os.environ, {"CONTENT_WATCH_HOME": str(self.root / "home"), "APIFY_TOKEN": "test-token"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_no_paid_run_without_a_standing_cap(self):
        opener = FakeOpener({})
        with self.assertRaises(FetchFailed) as failure:
            apify.fetch("https://www.instagram.com/p/CxYzSide01/", "instagram", self.root, Config(apify_enabled=False),
                        actor_key="instagram_post", opener=opener)
        self.assertEqual(failure.exception.detail, "spend_not_approved")
        self.assertEqual(opener.calls, [])

    def test_the_standing_cap_is_five_dollars(self):
        self.assertTrue(Config().apify_enabled)
        self.assertEqual(Config().apify_monthly_cap_usd, 5.0)

    def test_cap_reached_stops_before_the_call(self):
        apify.record_spend(4.995)
        opener = FakeOpener({})
        config = Config(apify_enabled=True, apify_monthly_cap_usd=5.0)
        with self.assertRaises(FetchFailed) as failure:
            apify.fetch("https://www.instagram.com/p/x/", "instagram", self.root, config, actor_key="instagram_post", opener=opener)
        self.assertEqual(failure.exception.detail, "spend_cap_reached")
        self.assertEqual(opener.calls, [])

    def test_carousel_run_downloads_every_slide_and_records_spend(self):
        opener = FakeOpener({
            "https://api.apify.com/v2/acts/apify~instagram-scraper/": (FIXTURES / "apify_instagram_sidecar.json").read_bytes(),
            "https://scontent.cdninstagram.example/s1.jpg": b"one",
            "https://scontent.cdninstagram.example/s2.mp4": b"two",
            "https://scontent.cdninstagram.example/s3.jpg": b"three",
        })
        config = Config(apify_enabled=True, apify_monthly_cap_usd=5.0)
        post = apify.fetch("https://www.instagram.com/p/CxYzSide01/", "instagram", self.root, config,
                           actor_key="instagram_post", opener=opener)
        self.assertEqual([p.name for p in post.media],
                         ["instagram_CxYzSide01_01.jpg", "instagram_CxYzSide01_02.mp4", "instagram_CxYzSide01_03.jpg"])
        self.assertEqual(post.media[1].read_bytes(), b"two")
        body = json.loads(opener.calls[0][1])
        self.assertEqual(body, {"directUrls": ["https://www.instagram.com/p/CxYzSide01/"], "resultsType": "posts",
                                "resultsLimit": 1, "addParentData": False})
        self.assertAlmostEqual(apify.month_spend(), 0.01)

    def test_tiktok_runs_are_started_then_polled(self):
        polls = iter([b'{"data": {"id": "run1", "status": "RUNNING"}}',
                      b'{"data": {"id": "run1", "status": "SUCCEEDED", "defaultDatasetId": "ds1"}}'])
        opener = FakeOpener({
            "https://api.apify.com/v2/acts/clockworks~tiktok-video-scraper/runs": b'{"data": {"id": "run1", "status": "READY"}}',
            "https://api.apify.com/v2/actor-runs/run1": lambda request: next(polls),
            "https://api.apify.com/v2/datasets/ds1/items": (FIXTURES / "apify_tiktok_video.json").read_bytes(),
            "https://api.apify.example/v2/key-value-stores/k/records/video.mp4": b"video",
            "https://api.apify.example/sub.vtt": b"WEBVTT",
        })
        config = Config(apify_enabled=True, apify_monthly_cap_usd=5.0)
        with mock.patch.object(apify.time, "sleep"):
            post = apify.fetch("https://www.tiktok.com/@tt.video/video/7430000000000000005", "tiktok", self.root,
                               config, actor_key="tiktok", opener=opener)
        self.assertEqual(post.media[0].read_bytes(), b"video")
        started = json.loads(opener.calls[0][1])
        self.assertNotIn("videoKvStoreIdOrName", started)  # nothing left on his Apify account to delete
        self.assertNotIn("run-sync", opener.calls[0][0])
        self.assertAlmostEqual(apify.month_spend(), 0.01)

    def test_a_run_that_times_out_still_counts_against_the_cap(self):
        opener = FakeOpener({"https://api.apify.com/": 408})
        config = Config(apify_enabled=True, apify_monthly_cap_usd=5.0)
        with self.assertRaises(FetchFailed):
            apify.fetch("https://www.instagram.com/reel/x/", "instagram", self.root, config, actor_key="instagram_reel", opener=opener)
        self.assertAlmostEqual(apify.month_spend(), 0.01)

    def test_a_youtube_short_backstop_downloads_the_file(self):
        opener = FakeOpener({
            "https://api.apify.com/v2/acts/marielise.dev~youtube-video-downloader/": b'[{"title": "A Short", "result": {"downloadUrl": "https://files.example/s.mp4"}}]',
            "https://files.example/s.mp4": b"short",
        })
        config = Config(apify_enabled=True, apify_monthly_cap_usd=5.0)
        post = apify.fetch_youtube_short("https://www.youtube.com/shorts/abcdefghijk", "abcdefghijk", self.root, config,
                                         {"title": "A Short", "author_name": "Chan"}, opener=opener)
        self.assertEqual(post.media[0].read_bytes(), b"short")
        self.assertEqual(json.loads(opener.calls[0][1])["quality"], "720p")
        self.assertAlmostEqual(apify.month_spend(), 0.06)

    def test_an_age_restricted_carousel_comes_through_the_downloader_in_slide_order(self):
        # 28 October 2026: Krish's carousel answered the scraper "The post is age-restricted"; the downloader gave
        # all 16 slides, each a JPEG under a .heic path.
        items = [{"status": True, "sourceUrl": "https://www.instagram.com/p/DfAY9PWFuEX/", "media": [
            {"url": "https://cdn.example/a_n.heic?stp=dst-jpg_e35", "fileType": "image/jpeg"},
            {"url": "https://cdn.example/b_n.heic?stp=dst-jpg_e35", "fileType": "image/jpeg"},
            {"url": "https://cdn.example/c.mp4?x=1", "fileType": "video/mp4"},
        ]}]
        opener = FakeOpener({
            "https://api.apify.com/v2/acts/snapinsta~instagram-downloader-api/": json.dumps(items).encode(),
            "https://cdn.example/a_n.heic": b"one",
            "https://cdn.example/b_n.heic": b"two",
            "https://cdn.example/c.mp4": b"three",
        })
        config = Config(apify_enabled=True, apify_monthly_cap_usd=5.0)
        post = apify.fetch_instagram_downloader("https://www.instagram.com/p/DfAY9PWFuEX/", "DfAY9PWFuEX", self.root,
                                                config, opener=opener)
        self.assertEqual([p.name for p in post.media],
                         ["instagram_DfAY9PWFuEX_01.jpg", "instagram_DfAY9PWFuEX_02.jpg", "instagram_DfAY9PWFuEX_03.mp4"])
        self.assertEqual(post.infer_shape(), "carousel")
        self.assertEqual(json.loads(opener.calls[0][1]), {"url": "https://www.instagram.com/p/DfAY9PWFuEX/"})
        self.assertAlmostEqual(apify.month_spend(), 0.002)

    def test_a_downloader_that_says_no_is_a_class(self):
        opener = FakeOpener({"https://api.apify.com/v2/acts/snapinsta~instagram-downloader-api/":
                             b'[{"status": false, "error": "This account is private"}]'})
        config = Config(apify_enabled=True, apify_monthly_cap_usd=5.0)
        with self.assertRaises(FetchFailed) as failure:
            apify.fetch_instagram_downloader("https://www.instagram.com/p/x/", "x", self.root, config, opener=opener)
        self.assertEqual(failure.exception.status_class, "login_wall")

    def test_out_of_credit_is_blocked(self):
        opener = FakeOpener({"https://api.apify.com/": 402})
        config = Config(apify_enabled=True, apify_monthly_cap_usd=5.0)
        with self.assertRaises(FetchFailed) as failure:
            apify.fetch("https://www.tiktok.com/@a/video/1", "tiktok", self.root, config, actor_key="tiktok", opener=opener)
        self.assertEqual((failure.exception.status_class, failure.exception.detail), ("blocked", "apify_out_of_credit"))


class ChainTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = mock.patch.dict(os.environ, {"CONTENT_WATCH_HOME": str(self.root / "home")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_falls_through_to_the_page_and_names_files_by_platform_and_id(self):
        def page(url, folder, timeout=30):
            for n in (1, 2):
                (folder / f"x{n}.jpg").write_bytes(b"slide%d" % n)
            from content_watcher.post import Post
            return Post("tiktok", url, "7430000000000000003", "slides.example",
                        media=[folder / "x1.jpg", folder / "x2.jpg"], method="tiktok_page")

        with mock.patch.object(gallerydl, "fetch", side_effect=FetchFailed("blocked", "refused")), \
                mock.patch.object(tiktok_page, "fetch", side_effect=page) as fallback, \
                mock.patch.object(apify, "fetch") as paid:
            result = fetch("https://www.tiktok.com/@slides.example/photo/7430000000000000003", self.root / "got", Config(), resolve=False)
        self.assertTrue(fallback.called)
        self.assertFalse(paid.called)
        self.assertEqual([a.method for a in result.attempts], ["gallerydl", "tiktok_page"])
        self.assertEqual([p.name for p in result.post.media],
                         ["tiktok_7430000000000000003_01.jpg", "tiktok_7430000000000000003_02.jpg"])
        self.assertTrue((self.root / "got" / "tiktok_7430000000000000003" / "post.json").is_file())

    def test_a_last_resort_that_can_only_say_other_never_hides_a_login_wall(self):
        # 28 October 2026, an Instagram post Krish pasted: every route refused it, and Apify named the login wall.
        with mock.patch.object(instagram_embed, "fetch", side_effect=FetchFailed("not_found", "ig_removed")), \
                mock.patch.object(ytdlp, "fetch_carousel", side_effect=FetchFailed("other", "no_media")), \
                mock.patch.object(instaloader_fetch, "fetch", side_effect=FetchFailed("other", "instaloader_error")), \
                mock.patch.object(apify, "fetch", side_effect=FetchFailed("login_wall", "apify_login_required")), \
                mock.patch.object(apify, "fetch_instagram_downloader", side_effect=FetchFailed("other", "apify_no_media")), \
                mock.patch.object(instagram_embed, "cover_only", side_effect=FetchFailed("other", "ig_embed_no_data")):
            result = fetch("https://www.instagram.com/p/DAbCdEfGhIj/", self.root / "got", Config(), resolve=False)
        self.assertIsNone(result.post)
        self.assertEqual((result.status_class, result.detail), ("login_wall", "apify_login_required"))
        self.assertEqual(result.attempts[-1].outcome, "other:ig_embed_no_data")

    def test_every_method_failing_reports_the_last_steps_class(self):
        with mock.patch.object(instagram_embed, "fetch", side_effect=FetchFailed("other", "ig_licensed_audio")), \
                mock.patch.object(ytdlp, "fetch", side_effect=FetchFailed("blocked", "empty_media_response")), \
                mock.patch.object(instaloader_fetch, "fetch", side_effect=FetchFailed("blocked", "rate_limited")), \
                mock.patch.object(apify, "fetch", side_effect=FetchFailed("blocked", "apify_blocked")), \
                mock.patch.object(apify, "fetch_instagram_downloader", side_effect=FetchFailed("other", "apify_no_media")), \
                mock.patch.object(instagram_embed, "cover_only", side_effect=FetchFailed("not_found", "ig_removed")):
            result = fetch("https://www.instagram.com/reel/DAbCdEfGhIj/", self.root / "got", Config(), resolve=False)
        self.assertIsNone(result.post)
        self.assertEqual(result.status_class, "not_found")
        self.assertEqual([a.outcome for a in result.attempts],
                         ["other:ig_licensed_audio", "blocked:empty_media_response", "blocked:rate_limited",
                          "blocked:apify_blocked", "other:apify_no_media", "not_found:ig_removed"])

    def test_chains_follow_the_spec_order(self):
        from content_watcher import urls
        from content_watcher.fetch import _methods
        names = lambda link: [name for name, _ in _methods(urls.parse(link), Config())]
        self.assertEqual(names("https://www.instagram.com/reel/DAbC/"),
                         ["instagram_embed", "ytdlp", "instaloader", "apify_instagram_reel", "apify_instagram_downloader",
                          "instagram_cover_only"])
        self.assertEqual(names("https://www.instagram.com/p/CxYz/"),
                         ["instagram_embed", "ytdlp_carousel", "instaloader", "apify_instagram_post",
                          "apify_instagram_downloader", "instagram_cover_only"])
        self.assertEqual(names("https://www.tiktok.com/@a/video/1"),
                         ["ytdlp", "gallerydl", "tiktok_page", "tikwm", "tikmate", "apify_tiktok"])
        self.assertEqual(names("https://www.tiktok.com/@a/photo/1"), ["gallerydl", "tiktok_page", "tikwm", "apify_tiktok"])
        self.assertEqual(names("https://youtu.be/dQw4w9WgXcQ"),
                         ["yt_oembed", "ytdlp", "ytdlp_mweb", "yt_transcript_api", "apify_youtube_transcript"])
        self.assertEqual(names("https://www.youtube.com/shorts/abcdefghijk"),
                         ["yt_oembed", "ytdlp", "ytdlp_mweb", "apify_youtube_short", "yt_transcript_api", "apify_youtube_transcript"])
        self.assertEqual(names("https://www.linkedin.com/feed/update/urn:li:activity:7250000000000000000/"),
                         ["linkedin_guest_page", "apify_linkedin_harvest", "apify_linkedin_supreme", "jina_reader"])
        # A plain page ends in its own words; a post on X, Threads or Facebook has none a page read could give.
        self.assertEqual(names("https://example.com/an-article"), ["ytdlp", "web_page"])
        self.assertEqual(names("https://x.com/a/status/1"), ["ytdlp"])
        with_cobalt = [name for name, _ in _methods(urls.parse("https://www.tiktok.com/@a/video/1"), Config(cobalt_url="http://localhost:9000"))]
        self.assertLess(with_cobalt.index("cobalt"), with_cobalt.index("apify_tiktok"))  # free before paid

    def test_a_removed_youtube_video_stops_at_the_check(self):
        with mock.patch.object(youtube_extra, "oembed", side_effect=FetchFailed("not_found", "yt_not_found")), \
                mock.patch.object(ytdlp, "fetch") as never:
            result = fetch("https://youtu.be/dQw4w9WgXcQ", self.root / "got", Config(), resolve=False)
        self.assertFalse(never.called)
        self.assertEqual((result.status_class, result.detail), ("not_found", "yt_not_found"))

    def test_youtube_words_become_a_text_card_when_the_video_will_not_come(self):
        def words(url, video_id, folder, meta):
            from content_watcher.post import Post
            post = Post("youtube", url, video_id, meta.get("author_name"), None, meta.get("title"), method="yt_transcript_api")
            base.text_post(post, folder, title=meta["title"], body="[0:00.0] the hook is everything")
            return post
        with mock.patch.object(youtube_extra, "oembed", return_value={"title": "A talk", "author_name": "Chan"}), \
                mock.patch.object(ytdlp, "fetch", side_effect=FetchFailed("blocked", "bot_check")), \
                mock.patch.object(youtube_extra, "transcript_api", side_effect=words):
            result = fetch("https://youtu.be/dQw4w9WgXcQ", self.root / "got", Config(), resolve=False)
        self.assertEqual(result.post.method, "yt_transcript_api")
        self.assertEqual(result.post.infer_shape(), "text")
        self.assertEqual([p.name for p in result.post.media], ["youtube_dQw4w9WgXcQ.md"])
        text = result.post.media[0].read_text()
        self.assertIn("Author: Chan", text)
        self.assertIn("the hook is everything", text)

    def test_a_method_that_breaks_never_costs_the_methods_after_it(self):
        # A connection reset inside one method used to leave fetch() and fail the link with nothing else tried.
        def page(url, folder, timeout=30):
            from content_watcher.post import Post
            (folder / "x.jpg").write_bytes(b"slide")
            return Post("tiktok", url, "7430000000000000003", media=[folder / "x.jpg"], method="tiktok_page")

        def lost_file(url, platform, folder):
            from content_watcher.post import Post
            return Post(platform, url, "7430000000000000003", media=[folder / "never-written.jpg"])

        link = "https://www.tiktok.com/@slides.example/photo/7430000000000000003"
        for broken in ({"side_effect": ConnectionResetError("https://secret.example")}, {"side_effect": lost_file}):
            with mock.patch.object(gallerydl, "fetch", **broken), mock.patch.object(tiktok_page, "fetch", side_effect=page):
                result = fetch(link, self.root / "got", Config(), resolve=False)
            self.assertEqual(result.post.method, "tiktok_page")
            self.assertRegex(result.attempts[0].outcome, r"^other:unexpected_(ConnectionResetError|FileNotFoundError)$")

    def test_a_pasted_article_becomes_a_text_post(self):
        article = " ".join(["The studio cut its edit time in half this year."] * 10)
        page = ("<html><head><title>Edit time | Site</title><meta property='og:title' content='Edit time, halved'>"
                "<meta name='author' content='Ada Example'></head><body><nav><p>Menu Home About</p></nav>"
                f"<script>var x = 'never';</script><article><p>{article}</p><p>Second &amp; last.</p></article>"
                "<div><p>Read more stories</p></div></body></html>")
        with mock.patch.object(ytdlp, "fetch", side_effect=FetchFailed("other", "unsupported_url")), \
                mock.patch.object(web_page, "_get", return_value=("https://site.example/edit", page)):
            result = fetch("https://site.example/edit?utm_source=x", self.root / "got", Config(), resolve=False)
        post = result.post
        self.assertEqual((post.platform, post.infer_shape(), post.author), ("web", "text", "Ada Example"))
        text = post.media[0].read_text()
        self.assertIn("# Edit time, halved", text)
        self.assertIn("Second & last.", text)
        for noise in ("never", "Menu Home", "Read more stories"):
            self.assertNotIn(noise, text)
        self.assertRegex(post.media[0].name, r"^web_[0-9a-f]{12}\.md$")  # two articles never share a name

    def test_a_page_behind_a_sign_in_or_with_no_article_is_named_as_one(self):
        words = "<p>" + "word " * 90 + "</p>"
        for url in ("https://accounts.google.com/v3/signin/identifier", "https://site.example/login?next=/a"):
            with self.assertRaises(FetchFailed) as caught:
                web_page.parse_page(words, url)
            self.assertEqual(caught.exception.status_class, "login_wall")
        with self.assertRaises(FetchFailed) as caught:
            web_page.parse_page("<nav>" + words + "</nav><p>Enable JavaScript.</p>", "https://site.example/a")
        self.assertEqual(caught.exception.detail, "web_no_text")
        web_page.parse_page(words, "https://site.example/what-is-sso")  # an article about signing in is an article

    def test_a_link_that_is_not_a_post_stops_at_once(self):
        with mock.patch.object(ytdlp, "fetch") as never:
            result = fetch("https://www.instagram.com/studio.example/", self.root / "got", Config(), resolve=False)
        self.assertFalse(never.called)
        self.assertEqual((result.status_class, result.detail), ("not_found", "unsupported_url"))


if __name__ == "__main__":
    unittest.main()
