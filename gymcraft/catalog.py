import json
from pathlib import Path

ROOT = Path(__file__).parent
GEAR = (
    "Dumbbells", "Bench", "Incline bench", "Barbell", "EZ bar", "Kettlebell",
    "Resistance band", "Pull-up bar", "Stability ball", "Cable machine",
    "Leg press machine", "Chest press machine", "Lat pulldown machine", "Shoulder press machine",
    "Leg curl machine", "Leg extension machine", "Other machine",
)


def load_catalog():
    entries = []
    for filename in ("catalog.json", "originals.json"):
        entries.extend(json.loads((ROOT / filename).read_text(encoding="utf-8")))
    return {entry["id"]: entry for entry in sorted(entries, key=lambda entry: entry["name"].casefold())}


def compatible(exercise, available):
    return all(gear == "Bodyweight" or gear in available for gear in exercise["gear"])
