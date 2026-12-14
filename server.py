# -*- coding: utf-8 -*-
"""
Created on Thu Jul 20 23:35:28 2017

@author: lenovo
"""
from array import array
import io
import json
import math
import os
import re
import tempfile
import time
import uuid
import wave
from pathlib import Path

from flask import Flask, jsonify, render_template, request
import speech_recognition as sr
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

try:
    import sounddevice as sd
except (ImportError, OSError):
    sd = None

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB upload cap

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR if os.access(BASE_DIR, os.W_OK) else Path(tempfile.gettempdir())
SPEECH_DATA_PATH = DATA_DIR / "speech data.txt"
REVIEWS_PATH = DATA_DIR / "reviews.json"
MAX_STORED_REVIEWS = 100
DEFAULT_PRODUCT_NAME = "General Product"

analyzer = SentimentIntensityAnalyzer()


def compound_to_rating(compound: float) -> float:
    """Map VADER compound score [-1.0, 1.0] to a 1.0..5.0 star rating."""
    clamped = max(-1.0, min(1.0, float(compound)))
    rating = 3.0 + (clamped * 2.0)
    return round(max(1.0, min(5.0, rating)), 1)


def classify_sentiment(compound: float) -> dict:
    """Return sentiment label, CSS tone class, and short label from VADER compound score."""
    if compound >= 0.5:
        return {"label": "Strongly Positive", "tone": "positive", "short": "Positive"}
    if compound >= 0.05:
        return {"label": "Positive", "tone": "positive", "short": "Positive"}
    if compound <= -0.5:
        return {"label": "Strongly Negative", "tone": "negative", "short": "Negative"}
    if compound <= -0.05:
        return {"label": "Negative", "tone": "negative", "short": "Negative"}
    return {"label": "Neutral", "tone": "neutral", "short": "Neutral"}


def normalize_product_name(name: str | None) -> str:
    """Clean a product name or fall back to DEFAULT_PRODUCT_NAME."""
    cleaned = re.sub(r"\s+", " ", (name or "")).strip()
    return cleaned[:80] if cleaned else DEFAULT_PRODUCT_NAME


def split_sentences(text: str) -> list[str]:
    """Split text into non-empty sentences for per-sentence breakdown."""
    parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text.strip()) if s.strip()]
    return parts or [text.strip()]


def load_reviews() -> list[dict]:
    """Load stored product reviews from disk."""
    if not REVIEWS_PATH.exists():
        return []
    try:
        data = json.loads(REVIEWS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def save_reviews(reviews: list[dict]) -> None:
    """Persist product reviews list to disk."""
    REVIEWS_PATH.write_text(
        json.dumps(reviews[:MAX_STORED_REVIEWS], indent=2),
        encoding="utf-8",
    )


def summarize_products(reviews: list[dict]) -> list[dict]:
    """Aggregate average rating out of 5 and review count per product."""
    grouped: dict[str, dict] = {}
    for rev in reviews:
        display_name = normalize_product_name(rev.get("product_name"))
        key = display_name.lower()
        entry = grouped.setdefault(
            key,
            {
                "product_name": display_name,
                "total_rating": 0.0,
                "count": 0,
                "latest_timestamp": rev.get("timestamp", ""),
            },
        )
        entry["total_rating"] += float(rev.get("rating", 3.0))
        entry["count"] += 1

    summaries = []
    for item in grouped.values():
        avg = round(item["total_rating"] / item["count"], 1)
        summaries.append(
            {
                "product_name": item["product_name"],
                "avg_rating": avg,
                "stars": int(round(avg)),
                "review_count": item["count"],
                "latest_timestamp": item["latest_timestamp"],
            }
        )
    summaries.sort(key=lambda x: (x["review_count"], x["avg_rating"]), reverse=True)
    return summaries


def get_product_summary(product_name: str, reviews: list[dict]) -> dict | None:
    """Return summary metrics for a specific product."""
    target = normalize_product_name(product_name).lower()
    for summary in summarize_products(reviews):
        if summary["product_name"].lower() == target:
            return summary
    return None


def analyze_review(text: str, product_name: str | None = None, source: str = "text") -> dict:
    """Analyze a product review, compute a 1-5 rating, persist review, and return details."""
    cleaned_text = text.strip()
    cleaned_product = normalize_product_name(product_name)
    SPEECH_DATA_PATH.write_text(cleaned_text, encoding="utf-8")

    scores = analyzer.polarity_scores(cleaned_text)
    rating = compound_to_rating(scores["compound"])
    stars = int(round(rating))
    classification = classify_sentiment(scores["compound"])

    sentence_breakdown = []
    sentences = split_sentences(cleaned_text)
    if len(sentences) > 1:
        for item in sentences:
            item_scores = analyzer.polarity_scores(item)
            item_class = classify_sentiment(item_scores["compound"])
            sentence_breakdown.append(
                {
                    "text": item,
                    "scores": item_scores,
                    "rating": compound_to_rating(item_scores["compound"]),
                    "label": item_class["label"],
                    "tone": item_class["tone"],
                }
            )

    review_record = {
        "id": uuid.uuid4().hex[:10],
        "product_name": cleaned_product,
        "text": cleaned_text,
        "rating": rating,
        "stars": stars,
        "label": classification["label"],
        "tone": classification["tone"],
        "compound": scores["compound"],
        "scores": scores,
        "source": source,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
    }

    reviews = load_reviews()
    reviews.insert(0, review_record)
    save_reviews(reviews)
    product_summary = get_product_summary(cleaned_product, reviews)

    formatted = f"[{cleaned_product}] {rating}/5 ★ | {cleaned_text} {scores}"
    return {
        "review_id": review_record["id"],
        "product_name": cleaned_product,
        "sentence": cleaned_text,
        "rating": rating,
        "stars": stars,
        "scores": scores,
        "sentiment_label": classification["label"],
        "sentiment_short": classification["short"],
        "tone": classification["tone"],
        "source": source,
        "sentence_breakdown": sentence_breakdown,
        "product_summary": product_summary,
        "value": formatted,
    }


def compute_rms(raw_pcm: bytes) -> float:
    """Compute root-mean-square amplitude for 16-bit signed little-endian PCM."""
    if len(raw_pcm) < 2:
        return 0.0
    samples = array("h")
    samples.frombytes(raw_pcm[: len(raw_pcm) - (len(raw_pcm) % 2)])
    if not samples:
        return 0.0
    mean_square = sum(sample * sample for sample in samples) / len(samples)
    return math.sqrt(mean_square)


def capture_server_audio(recognizer: sr.Recognizer) -> sr.AudioData:
    """Capture bounded microphone audio on the server with silence detection."""
    recognizer.operation_timeout = 10
    try:
        with sr.Microphone() as source:
            recognizer.adjust_for_ambient_noise(source, duration=0.5)
            return recognizer.listen(source, timeout=5, phrase_time_limit=8)
    except AttributeError:
        if sd is None:
            raise
        sample_rate = 16000
        chunk_seconds = 0.25
        chunk_frames = int(sample_rate * chunk_seconds)
        max_chunks = int(6.0 / chunk_seconds)
        silence_threshold = 220
        trailing_silence_limit = int(1.5 / chunk_seconds)

        chunks = []
        heard_speech = False
        silent_chunks = 0

        with sd.RawInputStream(samplerate=sample_rate, channels=1, dtype="int16") as stream:
            for _ in range(max_chunks):
                data, _ = stream.read(chunk_frames)
                raw = bytes(data)
                chunks.append(raw)
                rms = compute_rms(raw)
                if rms >= silence_threshold:
                    heard_speech = True
                    silent_chunks = 0
                elif heard_speech:
                    silent_chunks += 1
                    if silent_chunks >= trailing_silence_limit:
                        break

        if not heard_speech:
            raise sr.WaitTimeoutError("No speech volume detected from microphone.")

        return sr.AudioData(b"".join(chunks), sample_rate, 2)


def transcribe_audio_data(recognizer: sr.Recognizer, audio: sr.AudioData) -> str:
    """Transcribe AudioData using Google Speech Recognition with a bounded timeout."""
    recognizer.operation_timeout = 10
    return recognizer.recognize_google(audio)


@app.route("/")
def index():
    selected_product = request.args.get("product", "").strip()
    all_reviews = load_reviews()
    product_summaries = summarize_products(all_reviews)

    if selected_product:
        filtered = [
            r for r in all_reviews
            if r.get("product_name", "").lower() == selected_product.lower()
        ]
    else:
        filtered = all_reviews

    total_reviews = len(all_reviews)
    overall_avg = (
        round(sum(float(r.get("rating", 3.0)) for r in all_reviews) / total_reviews, 1)
        if total_reviews
        else 0.0
    )

    return render_template(
        "template.html",
        reviews=filtered[:12],
        product_summaries=product_summaries,
        selected_product=selected_product,
        total_reviews=total_reviews,
        overall_avg=overall_avg,
    )


@app.route("/process")
def process_page():
    selected_product = request.args.get("product", "").strip()
    product_summaries = summarize_products(load_reviews())
    return render_template(
        "process.html",
        selected_product=selected_product,
        product_summaries=product_summaries,
    )


@app.route("/developers")
def developers():
    return render_template("my.html")


@app.route("/api/health")
def health():
    return jsonify(
        {
            "status": "ok",
            "sounddevice_available": sd is not None,
        }
    )


@app.route("/api/reviews", methods=["GET", "DELETE"])
def reviews_api():
    if request.method == "DELETE":
        save_reviews([])
        return jsonify({"ok": True, "reviews": [], "products": []})

    product_filter = request.args.get("product", "").strip()
    reviews = load_reviews()
    if product_filter:
        filtered = [
            r for r in reviews
            if r.get("product_name", "").lower() == product_filter.lower()
        ]
    else:
        filtered = reviews
    return jsonify(
        {
            "ok": True,
            "reviews": filtered,
            "products": summarize_products(reviews),
        }
    )


@app.route("/api/reviews/<review_id>", methods=["DELETE"])
def delete_review_api(review_id: str):
    reviews = load_reviews()
    remaining = [r for r in reviews if r.get("id") != review_id]
    save_reviews(remaining)
    return jsonify({"ok": True, "reviews": remaining, "products": summarize_products(remaining)})


@app.route("/api/history", methods=["GET", "DELETE"])
def history_api():
    """Alias for /api/reviews for backward compatibility."""
    if request.method == "DELETE":
        save_reviews([])
        return jsonify({"ok": True, "history": []})
    return jsonify({"ok": True, "history": load_reviews()})


@app.route("/analyze", methods=["POST"])
def analyze_text():
    product_name = request.form.get("product_name", "")
    text = request.form.get("text", "").strip()
    if not text:
        return render_template(
            "output2.html",
            error="Please enter your review text to generate a rating.",
            product_name=normalize_product_name(product_name),
        )
    result = analyze_review(text, product_name=product_name, source="text")
    return render_template("output2.html", **result)


@app.route("/api/analyze-text", methods=["POST"])
def api_analyze_text():
    payload = request.get_json(silent=True) or {}
    product_name = payload.get("product_name", "")
    text = str(payload.get("text", "")).strip()
    if not text:
        return jsonify({"ok": False, "error": "Please enter your review text to generate a rating."}), 400
    result = analyze_review(text, product_name=product_name, source="text")
    return jsonify({"ok": True, **result})


@app.route("/api/analyze-audio", methods=["POST"])
def api_analyze_audio():
    if "audio" not in request.files:
        return jsonify({"ok": False, "error": "No audio recording was uploaded."}), 400

    audio_bytes = request.files["audio"].read()
    if not audio_bytes:
        return jsonify({"ok": False, "error": "Recorded audio is empty. Please speak your review again."}), 400

    product_name = request.form.get("product_name", "")
    recognizer = sr.Recognizer()
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            sample_rate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
        if not frames or sample_width not in (1, 2, 4) or sample_rate <= 0 or channels <= 0:
            raise ValueError("Invalid PCM WAV parameters.")
        if channels > 1:
            frame_step = sample_width * channels
            frames = b"".join(
                frames[i : i + sample_width] for i in range(0, len(frames), frame_step)
            )
        audio = sr.AudioData(frames, sample_rate, sample_width)
        transcript = transcribe_audio_data(recognizer, audio)
    except (ValueError, EOFError, wave.Error):
        return jsonify(
            {"ok": False, "error": "Unsupported audio format. Expected a valid PCM WAV recording."}
        ), 400
    except sr.UnknownValueError:
        return jsonify(
            {"ok": False, "error": "Could not understand your voice review. Please speak clearly and try again."}
        ), 422
    except sr.RequestError as exc:
        return jsonify(
            {"ok": False, "error": f"Speech recognition service unavailable: {exc}"}
        ), 503
    except TimeoutError:
        return jsonify(
            {"ok": False, "error": "Speech recognition timed out. Check your internet connection and try again."}
        ), 504

    if not transcript.strip():
        return jsonify(
            {"ok": False, "error": "No speech detected in the recording. Please try again."}
        ), 422

    result = analyze_review(transcript, product_name=product_name, source="voice")
    return jsonify({"ok": True, **result})


@app.route("/my-link/")
def listen_and_analyze():
    product_name = request.args.get("product_name", "")
    recognizer = sr.Recognizer()
    mic_errors = (OSError, AttributeError) + ((sd.PortAudioError,) if sd is not None else ())
    try:
        audio = capture_server_audio(recognizer)
        transcript = transcribe_audio_data(recognizer, audio)
    except (sr.WaitTimeoutError, TimeoutError):
        return render_template(
            "output2.html",
            error="No speech detected before timeout. Speak clearly near your microphone or use Browser Voice / Text input.",
            product_name=normalize_product_name(product_name),
        )
    except sr.UnknownValueError:
        return render_template(
            "output2.html",
            error="Could not understand the audio. Please speak clearly and try again.",
            product_name=normalize_product_name(product_name),
        )
    except sr.RequestError as exc:
        return render_template(
            "output2.html",
            error=f"Speech recognition service unavailable: {exc}",
            product_name=normalize_product_name(product_name),
        )
    except mic_errors as exc:
        return render_template(
            "output2.html",
            error=f"Server microphone unavailable: {exc}",
            product_name=normalize_product_name(product_name),
        )

    if not transcript.strip():
        return render_template(
            "output2.html",
            error="Speech recognition returned empty text. Please try again.",
            product_name=normalize_product_name(product_name),
        )

    result = analyze_review(transcript, product_name=product_name, source="server-mic")
    return render_template("output2.html", **result)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
