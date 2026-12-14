# Product Review & Rating System (Voice + Text)

A Flask web application that lets users review **any product** using **voice** or **text** and automatically generates an overall **star rating out of 5** (`1.0` to `5.0`) using **VADER** sentiment analysis (`vaderSentiment`).

## How Rating Works

- Text or transcribed voice input is scored with VADER's compound polarity (`-1.0` to `+1.0`).
- Compound score maps cleanly to a 5-star scale:
  $$\text{rating} = \text{round}(\text{clamp}(3.0 + 2.0 \times \text{compound}, 1.0, 5.0), 1)$$
  - `+1.0` → `5.0 / 5` (Strongly Positive)
  - `0.0` → `3.0 / 5` (Neutral)
  - `-1.0` → `1.0 / 5` (Strongly Negative)

## Features

- **Text Product Reviews (`/`, `/analyze`, `POST /api/analyze-text`)**: Enter any product name and review text (with sample chips and per-sentence breakdown).
- **Voice Product Reviews (`/process`, `POST /api/analyze-audio`, `/my-link/`)**: Browser WAV recorder with live mic meter, 8s cap, **Stop & Rate / 5**, auto-stop on silence, and bounded server-mic fallback.
- **Product Ratings Overview & Review Feed (`GET/DELETE /api/reviews`)**: Persists reviews in `reviews.json`, aggregates average rating out of 5 per product, and lets users filter or remove reviews.

## Setup & Running Locally

1. Create and activate a virtual environment:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

2. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```

3. Run the Flask server:
   ```powershell
   .\.venv\Scripts\python.exe server.py
   ```

4. Open `http://127.0.0.1:5000` in your browser.

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
