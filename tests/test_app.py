import io
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import speech_recognition as sr

import server


def make_silent_wav_bytes(duration_sec: float = 0.2, sample_rate: int = 16000) -> bytes:
    """Create a valid 16-bit mono PCM WAV buffer for upload tests."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * int(duration_sec * sample_rate))
    return buf.getvalue()


class ProductReviewAppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.orig_speech_path = server.SPEECH_DATA_PATH
        self.orig_reviews_path = server.REVIEWS_PATH
        server.SPEECH_DATA_PATH = Path(self.tmp_dir.name) / "speech data.txt"
        server.REVIEWS_PATH = Path(self.tmp_dir.name) / "reviews.json"
        self.client = server.app.test_client()

    def tearDown(self):
        server.SPEECH_DATA_PATH = self.orig_speech_path
        server.REVIEWS_PATH = self.orig_reviews_path
        self.tmp_dir.cleanup()

    def test_compound_to_rating_mapping(self):
        self.assertEqual(server.compound_to_rating(1.0), 5.0)
        self.assertEqual(server.compound_to_rating(0.0), 3.0)
        self.assertEqual(server.compound_to_rating(-1.0), 1.0)
        self.assertEqual(server.compound_to_rating(2.5), 5.0)
        self.assertEqual(server.compound_to_rating(-2.5), 1.0)

    def test_pages_and_static_assets(self):
        paths = [
            "/",
            "/process",
            "/developers",
            "/api/health",
            "/static/style/style.css",
            "/static/css/stylet.css",
            "/static/js/recorder.js",
            "/static/images/1.jpg",
            "/static/images/mic2.gif",
            "/static/images/pr2.gif",
            "/static/images/CARTOON.gif",
            "/static/images/lazy.png",
            "/static/fonts/MANIFESTO.ttf",
        ]
        for path in paths:
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, f"Expected 200 for {path}")
            resp.close()

    def test_text_review_rating_and_product_summary(self):
        empty = self.client.post("/analyze", data={"product_name": "Headphones", "text": "   "})
        self.assertEqual(empty.status_code, 200)
        self.assertIn(b"Please enter your review text", empty.data)

        r1 = self.client.post(
            "/api/analyze-text",
            json={
                "product_name": "Wireless Headphones",
                "text": "I love the sound quality! Battery life is great too.",
            },
        )
        self.assertEqual(r1.status_code, 200)
        d1 = r1.get_json()
        self.assertTrue(d1["ok"])
        self.assertEqual(d1["product_name"], "Wireless Headphones")
        self.assertGreaterEqual(d1["rating"], 4.0)
        self.assertLessEqual(d1["rating"], 5.0)
        self.assertEqual(len(d1["sentence_breakdown"]), 2)
        self.assertEqual(d1["product_summary"]["review_count"], 1)

        r2 = self.client.post(
            "/analyze",
            data={
                "product_name": "Wireless Headphones",
                "text": "Terrible microphone, very disappointed.",
            },
        )
        self.assertEqual(r2.status_code, 200)
        self.assertIn(b"/ 5", r2.data)
        self.assertIn(b"across 2 reviews", r2.data)

    def test_reviews_api_filter_and_delete(self):
        self.client.post("/api/analyze-text", json={"product_name": "Laptop", "text": "Fast and reliable!"})
        self.client.post("/api/analyze-text", json={"product_name": "Mouse", "text": "Cheap plastic feel."})

        all_resp = self.client.get("/api/reviews")
        self.assertEqual(len(all_resp.get_json()["reviews"]), 2)
        self.assertEqual(len(all_resp.get_json()["products"]), 2)

        filtered = self.client.get("/api/reviews?product=Laptop")
        filtered_reviews = filtered.get_json()["reviews"]
        self.assertEqual(len(filtered_reviews), 1)
        review_id = filtered_reviews[0]["id"]

        del_one = self.client.delete(f"/api/reviews/{review_id}")
        self.assertEqual(len(del_one.get_json()["reviews"]), 1)

        cleared = self.client.delete("/api/reviews")
        self.assertEqual(cleared.get_json()["reviews"], [])

    def test_voice_review_upload_and_validation(self):
        missing = self.client.post("/api/analyze-audio")
        self.assertEqual(missing.status_code, 400)

        bad_fmt = self.client.post(
            "/api/analyze-audio",
            data={"product_name": "Camera", "audio": (io.BytesIO(b"not-a-wav"), "bad.wav")},
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_fmt.status_code, 400)

        wav_data = make_silent_wav_bytes()
        with patch("server.transcribe_audio_data", return_value="Amazing camera, crisp photos and super fast focus!"):
            ok_resp = self.client.post(
                "/api/analyze-audio",
                data={"product_name": "Mirrorless Camera", "audio": (io.BytesIO(wav_data), "rec.wav")},
                content_type="multipart/form-data",
            )
        self.assertEqual(ok_resp.status_code, 200)
        payload = ok_resp.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["product_name"], "Mirrorless Camera")
        self.assertEqual(payload["source"], "voice")
        self.assertGreaterEqual(payload["rating"], 4.0)

        with patch("server.transcribe_audio_data", side_effect=sr.UnknownValueError()):
            unintelligible = self.client.post(
                "/api/analyze-audio",
                data={"product_name": "Mirrorless Camera", "audio": (io.BytesIO(wav_data), "rec.wav")},
                content_type="multipart/form-data",
            )
        self.assertEqual(unintelligible.status_code, 422)

    def test_server_mic_timeout_handled_gracefully(self):
        with patch("server.capture_server_audio", side_effect=sr.WaitTimeoutError("No speech")):
            resp = self.client.get("/my-link/?product_name=Speaker")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"No speech detected before timeout", resp.data)


if __name__ == "__main__":
    unittest.main()
