import base64
import csv
import json
import mimetypes
import os
import sys
import time
from pathlib import Path
from typing import List

import requests

# API Configuration
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_URL = f"{OLLAMA_BASE_URL}/api/generate"
MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5vl:7b")

# If OPENROUTER_API_KEY is set, OpenRouter is used instead of Ollama
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
OPENROUTER_BASE_URL = os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
OPENROUTER_MODEL = os.environ.get("OPENROUTER_MODEL", "nvidia/nemotron-3.5-super-vl:free")
_health_cache = {"at": 0.0, "ok": False}


def check_ollama_health() -> bool:
    """Check if the LLM backend is reachable, without waiting on model inference."""
    if OPENROUTER_API_KEY:
        # cached so the UI's 2s polling doesn't hit OpenRouter every time
        if time.monotonic() - _health_cache["at"] > 60:
            try:
                r = requests.get(f"{OPENROUTER_BASE_URL}/key", headers=_openrouter_headers(), timeout=5)
                _health_cache["ok"] = r.status_code == 200
            except Exception:
                _health_cache["ok"] = False
            _health_cache["at"] = time.monotonic()
        return _health_cache["ok"]
    try:
        # /api/tags just lists installed models - it answers instantly even while
        # Ollama is mid-inference on another request, unlike /api/generate which
        # would queue behind it and falsely look "offline" under load.
        response = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=2)
        return response.status_code == 200
    except Exception:
        return False

def _openrouter_headers() -> dict:
    return {"Authorization": f"Bearer {OPENROUTER_API_KEY}"}


# Output files
ADOBE_CSV_OUTPUT = "adobe_stock_upload.csv"
SHUTTERSTOCK_CSV_OUTPUT = "shutterstock_upload.csv"


# Shutterstock category keywords for automatic classification
SHUTTERSTOCK_CATEGORY_KEYWORDS = {
    "Nature": {
        "nature", "forest", "mountain", "sky", "tree", "trees", "water",
        "river", "sea", "ocean", "lake", "landscape", "sunset", "sunrise",
    },
    "People": {
        "person", "people", "man", "woman", "child", "children",
        "face", "portrait", "human",
    },
    "Technology": {
        "technology", "computer", "ai", "robot", "digital",
        "network", "data", "software", "hardware",
    },
    "Business/Finance": {
        "business", "finance", "office", "corporate",
        "money", "startup", "marketing", "economy",
    },
    "Food and drink": {
        "food", "drink", "meal", "coffee", "tea",
        "fruit", "vegetable", "restaurant", "cuisine",
    },
    "Animals/Wildlife": {
        "animal", "animals", "wildlife", "dog", "cat",
        "bird", "fish", "horse", "pet",
    },
    "Buildings/Landmarks": {
        "building", "buildings", "architecture", "city",
        "urban", "landmark", "skyscraper", "house",
    },
    "Backgrounds/Textures": {
        "background", "texture", "pattern", "wallpaper", "abstract",
    },
    "Sports/Recreation": {
        "sport", "sports", "fitness", "exercise",
        "training", "gym", "game",
    },
    "Healthcare/Medical": {
        "medical", "health", "doctor", "hospital",
        "medicine", "healthcare",
    },
}


def infer_shutterstock_categories(tags: List[str]) -> str:
    """Infer Shutterstock categories from image tags."""
    scores = {}
    for category, keywords in SHUTTERSTOCK_CATEGORY_KEYWORDS.items():
        scores[category] = sum(1 for tag in tags if tag in keywords)

    matched = [cat for cat, score in scores.items() if score > 0]
    matched.sort(key=lambda c: scores[c], reverse=True)

    return ", ".join(matched[:2])


def load_image(image_path: str) -> str:
    """Load and encode image to base64."""
    with open(image_path, "rb") as image_file:
        return base64.b64encode(image_file.read()).decode("utf-8")


def _request_image_metadata(image_path: str) -> dict:
    """Make a single Ollama call and parse title/keywords from the JSON response."""
    image_base64 = load_image(image_path)

    prompt = (
        "Analyze this stock image and respond with ONLY a JSON object, no other text, "
        'in this exact shape: {"title": "...", "keywords": ["...", "..."], "editorial": false}. '
        "\n\n"
        "TITLE: write it like a news headline, not a list of words. It must be a unique, "
        "detailed sentence or phrase that answers Who, What, When, Where, and Why, and "
        "captures the mood or concept. Include helpful details about angle, focus, or "
        "composition (e.g. close-up, aerial view, copy space, horizontal). "
        "Do not repeat words or phrases. Do not include links, camera info, or trademarks. "
        "Never merely list keywords as the title.\n"
        "Good: 'Seamless pattern of a Shiba Inu dog with blue, red and pink floral "
        "background elements.' "
        "Bad: 'Dog Pattern' (too short/general) or 'Pattern. Background. Dogs. Flowers.' "
        "(just a keyword list).\n\n"
        "KEYWORDS: 15 to 40 lowercase single words or short compound words, specific and "
        "precise, tailored exactly to this image. List the most important, most "
        "descriptive keywords FIRST, in descending order of relevance — search ranking "
        "weighs earlier keywords more heavily. Cover concrete elements shown plus "
        "broader topics, feelings, concepts, or associations, including composition terms "
        "like close-up, aerial view, copy space, or horizontal/vertical when relevant. "
        "Pick one singular or plural form per concept and do not repeat the same word or "
        "compound word in different forms, do not include unrelated terms, links, camera "
        "info, or trademarks.\n"
        "Good: illustration, graphic, color, wallpaper, textile, background, creative, "
        "design, decorative, art, pattern, modern, yellow, dog, shiba inu, gold, flower, "
        "blue, natural, seamless, floral.\n"
        "Bad: repeating variants like dog, dogs, dogging, dogged, doggy, dog standing, dog "
        "sitting, dog walking, smiling dog, golden dog, or unrelated terms like cats, "
        "people, doctor, husky.\n\n"
        "EDITORIAL: set editorial to true only if the image contains recognizable people, "
        "private property, brand logos, or trademarks that make it unsuitable for "
        "commercial licensing without a release. Otherwise set it to false."
    )

    if OPENROUTER_API_KEY:
        mime = mimetypes.guess_type(image_path)[0] or "image/jpeg"
        payload = {
            "model": OPENROUTER_MODEL,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image_base64}"}},
            ]}],
        }
        response = requests.post(
            f"{OPENROUTER_BASE_URL}/chat/completions",
            json=payload, headers=_openrouter_headers(), timeout=180,
        )
        response.raise_for_status()
        raw = response.json()["choices"][0]["message"]["content"] or ""
        # some models wrap the JSON in prose or ```json fences
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            raw = raw[start:end + 1]
    else:
        payload = {
            "model": MODEL,
            "prompt": prompt,
            "images": [image_base64],
            "format": "json",
            "stream": False,
            "options": {"num_ctx": 8192},
        }
        response = requests.post(OLLAMA_URL, json=payload, timeout=180)
        response.raise_for_status()
        raw = response.json().get("response", "")

    try:
        data = json.loads(raw)
        title = str(data.get("title", "")).strip() or "Stock image"
        keywords = [str(k).strip().lower() for k in data.get("keywords", []) if str(k).strip()]
        editorial = bool(data.get("editorial", False))
    except (json.JSONDecodeError, AttributeError):
        print(f"⚠ Model returned invalid JSON, retrying: {raw[:200]!r}")
        raise ValueError("invalid JSON from model")

    unique_keywords = list(dict.fromkeys(keywords))[:50]
    return {"title": title, "keywords": unique_keywords, "editorial": editorial}


def generate_image_metadata(image_path: str, retries: int = 1) -> dict:
    """Generate title and keywords for an image in a single model call, retrying once on failure."""
    last_error = None
    for attempt in range(retries + 1):
        try:
            return _request_image_metadata(image_path)
        except requests.exceptions.HTTPError as e:
            last_error = e
            print(f"HTTP Error: {e.response.status_code} - {e.response.text}")
            if e.response.status_code == 429:
                time.sleep(10)  # free-tier rate limit
        except Exception as e:
            last_error = e
            print(f"Error generating metadata for {image_path} (attempt {attempt + 1}): {e}")

    raise RuntimeError(f"Failed to generate metadata for {image_path}") from last_error


def generate_image_keywords(image_path: str) -> List[str]:
    """Generate keywords for an image using vision model."""
    return generate_image_metadata(image_path)["keywords"]


def generate_image_description(image_path: str) -> str:
    """Generate a descriptive title for an image using vision model."""
    return generate_image_metadata(image_path)["title"]


def _load_existing_rows(csv_path: Path) -> dict:
    """Load previously written CSV rows keyed by filename, for resuming interrupted batches."""
    if not csv_path.exists():
        return {}
    with open(csv_path, newline="", encoding="utf-8") as f:
        return {row["Filename"]: row for row in csv.DictReader(f)}


ADOBE_FIELDNAMES = ["Filename", "Title", "Keywords", "Category", "Releases"]
SHUTTERSTOCK_FIELDNAMES = [
    "Filename", "Description", "Keywords", "Categories",
    "Editorial", "Mature content", "illustration",
]


def _write_csv(csv_path: Path, fieldnames: List[str], rows: dict) -> None:
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows.values())


def main() -> None:
    """Main entry point: process images and generate CSV files."""
    image_dir = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()

    # Collect all image files
    image_files = []
    for ext in ("*.jpg", "*.jpeg", "*.png", "*.gif", "*.bmp"):
        image_files.extend(sorted(image_dir.glob(ext)))

    adobe_csv_path = image_dir / ADOBE_CSV_OUTPUT
    shutterstock_csv_path = image_dir / SHUTTERSTOCK_CSV_OUTPUT

    # Resume from any previously generated CSVs so a crash mid-batch doesn't
    # force re-processing images already done (each image costs a model call).
    adobe_rows = _load_existing_rows(adobe_csv_path)
    shutterstock_rows = _load_existing_rows(shutterstock_csv_path)

    # Process each image
    for idx, image_path in enumerate(image_files, 1):
        if image_path.name in adobe_rows:
            print(f"[{idx}/{len(image_files)}] {image_path.name} - already processed, skipping")
            continue

        print(f"[{idx}/{len(image_files)}] {image_path.name}")

        try:
            metadata = generate_image_metadata(str(image_path))
            keywords_list = metadata["keywords"]
            description = metadata["title"]
            categories = infer_shutterstock_categories(keywords_list)

            keywords = ", ".join(keywords_list)

            adobe_rows[image_path.name] = {
                "Filename": image_path.name,
                "Title": description,
                "Keywords": keywords,
                "Category": "3",
                "Releases": "Ivan Karpenko",
            }

            shutterstock_rows[image_path.name] = {
                "Filename": image_path.name,
                "Description": description,
                "Keywords": keywords,
                "Categories": categories,
                "Editorial": "no",
                "Mature content": "no",
                "illustration": "no",
            }

            print(f"  ✓ {description}")
            print(f"    Categories: {categories or 'none'}")

        except Exception as e:
            print(f"  ✗ Error: {e}")
            continue

        # Write after every image so a crash/kill mid-batch still leaves valid,
        # resumable CSVs on disk instead of losing the whole run's progress.
        _write_csv(adobe_csv_path, ADOBE_FIELDNAMES, adobe_rows)
        _write_csv(shutterstock_csv_path, SHUTTERSTOCK_FIELDNAMES, shutterstock_rows)

    print("✓ CSV files generated successfully")


if __name__ == "__main__":
    main()
