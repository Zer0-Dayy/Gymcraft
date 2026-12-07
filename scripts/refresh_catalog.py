"""Build the bundled exercise catalog from credited, redistributable wger entries.

Requires Pillow and FFmpeg. Run from the project root. Review catalog and media
changes before committing them. Runtime requests never contact wger.
"""

import concurrent.futures
import io
import json
import re
import subprocess
import tempfile
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "gymcraft" / "static" / "media"
BASE = "https://wger.de/api/v2/"
LICENSES = {
    1: ("CC BY-SA 3.0", "https://creativecommons.org/licenses/by-sa/3.0/"),
    2: ("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/"),
    3: ("CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/"),
    4: ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"),
}

EQUIPMENT = {
    "none (bodyweight exercise)": "Bodyweight", "Dumbbell": "Dumbbells",
    "Barbell": "Barbell", "SZ-Bar": "EZ bar", "Bench": "Bench",
    "Incline bench": "Incline bench", "Cable machine": "Cable machine",
    "Pull-up bar": "Pull-up bar", "Resistance band": "Resistance band",
    "Kettlebell": "Kettlebell", "Swiss Ball": "Stability ball", "Gym mat": "Bodyweight",
}

# Canonical names, verified stations and concise coaching for the preset exercises.
OVERRIDES = {
    81: ("Single-arm dumbbell row", ["Dumbbells", "Bench"], "Row", "weighted", [
        "Support one knee and hand on a bench with a dumbbell in the other hand.",
        "Keep your torso still as you pull your elbow toward your hip.",
        "Lower the dumbbell under control. Repeat on both sides.",
    ]),
    129: ("Machine chest press", ["Chest press machine"], "Horizontal push", "weighted", [
        "Adjust the seat so the handles are level with the middle of your chest.",
        "Keep both feet planted and your back on the pad. Press forward smoothly.",
        "Bring the handles back under control to a comfortable depth.",
    ]),
    203: ("Dumbbell goblet squat", ["Dumbbells"], "Squat", "weighted", [
        "Hold a dumbbell vertically against your chest and plant your feet shoulder-width apart.",
        "Sit down between your hips as your knees track in the direction of your toes.",
        "Push through your whole foot to stand. Keep the dumbbell close.",
    ]),
    355: ("Lat pulldown", ["Lat pulldown machine"], "Vertical pull", "weighted", [
        "Adjust the thigh pad to hold your legs down and take a comfortable overhand grip.",
        "Sit tall and pull your elbows down until the bar approaches your upper chest.",
        "Let your arms extend slowly. Keep your torso steady.",
    ]),
    366: ("Seated leg curl", ["Leg curl machine"], "Hinge", "weighted", [
        "Set the seat so your knees line up with the machine pivot. Adjust the pad above your heels.",
        "Curl the pad down and back by bending your knees while keeping your hips on the seat.",
        "Extend your legs slowly to return.",
    ]),
    369: ("Machine leg extension", ["Leg extension machine"], "Squat", "weighted", [
        "Align your knees with the machine pivot and set the shin pad above your ankles.",
        "Straighten your legs smoothly, keeping your hips on the seat.",
        "Lower under control until your knees return to a comfortable bend.",
    ]),
    371: ("Leg press", ["Leg press machine"], "Squat", "weighted", [
        "Adjust the seat and place both feet flat on the platform about shoulder-width apart.",
        "Bend your knees until you reach a comfortable depth with your lower back supported.",
        "Push through your whole foot to extend your legs smoothly.",
    ]),
    475: ("Pull-up", ["Pull-up bar"], "Vertical pull", "reps", [
        "Take a comfortable overhand grip and begin with your arms extended.",
        "Pull your elbows toward your ribs. Rise until your chin clears the bar.",
        "Lower yourself under control. Use the assisted variation if you need help completing reps.",
    ]),
    537: ("Incline dumbbell press", ["Dumbbells", "Incline bench"], "Horizontal push", "weighted", [
        "Set a low incline and plant both feet. Hold a dumbbell at each side of your chest.",
        "Press the weights up while keeping your shoulders supported against the bench.",
        "Lower at a controlled pace to a comfortable depth.",
    ]),
    543: ("Machine shoulder press", ["Shoulder press machine"], "Vertical push", "weighted", [
        "Set the seat so the handles start around shoulder height.",
        "Hold the handles and press overhead with your back supported.",
        "Lower the handles slowly to your starting position.",
    ]),
    567: ("Dumbbell shoulder press", ["Dumbbells"], "Vertical push", "weighted", [
        "Start with a dumbbell at each shoulder and your ribs over your pelvis.",
        "Press overhead smoothly. Keep your wrists over your elbows.",
        "Lower the weights under control to shoulder height.",
    ]),
    1117: ("Seated cable row", ["Cable machine"], "Row", "weighted", [
        "Attach a row handle, plant your feet and sit upright.",
        "Pull the handle toward your lower ribs by moving your elbows back.",
        "Reach forward slowly while keeping your torso steady.",
    ]),
    1652: ("Dumbbell Romanian deadlift", ["Dumbbells"], "Hinge", "weighted", [
        "Hold the dumbbells in front of your thighs. Soften your knees.",
        "Send your hips back, keeping the weights close to your legs and your back steady.",
        "Stand by driving your hips forward when you feel a stretch in your hamstrings.",
    ]),
    2669: ("Bent-over dumbbell row", ["Dumbbells"], "Row", "weighted", [
        "Hold a dumbbell in each hand. Bend your knees slightly and hinge at the hips.",
        "Keep your back steady and pull the dumbbells toward your lower ribs.",
        "Lower both weights under control without changing your torso angle.",
    ]),
    2623: ("Plate-loaded lat pulldown", ["Lat pulldown machine"], "Vertical pull", "weighted", [
        "Load both sides evenly and adjust the seat and thigh support.",
        "Settle into the seat and drive your elbows down toward your sides.",
        "Allow the handles to rise under control.",
    ]),
}

# Known third-party attributions and names that combine different movements.
EXCLUDE = {"athlean-x", "workout guru", "musclewiki", "bodybuilding.com"}


class Instructions(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.fragments = []
        self.feed(html)

    def handle_data(self, data):
        self.fragments.append(data)

    def handle_starttag(self, name, attrs):
        if name in {"p", "li", "br", "div", "h1", "h2", "h3"}:
            self.fragments.append("\n")

    def handle_endtag(self, name):
        if name in {"p", "li", "div", "h1", "h2", "h3"}:
            self.fragments.append("\n")

    def paragraphs(self):
        return [line for part in "".join(self.fragments).splitlines()
                if (line := " ".join(part.split()))]


def read_url(url):
    if urlsplit(url).hostname != "wger.de" or not url.startswith("https://"):
        raise ValueError(f"Unexpected source: {url}")
    for attempt in range(3):
        try:
            request = Request(url, headers={"User-Agent": "Gymcraft catalog builder"})
            with urlopen(request, timeout=25) as response:
                if urlsplit(response.url).hostname != "wger.de":
                    raise ValueError(f"Unexpected redirect: {response.url}")
                return response.read(45 * 1024 * 1024)
        except OSError:
            if attempt == 2:
                raise
            time.sleep(attempt + 1)


def page(offset=0, size=100):
    query = urlencode({"language__code": "en", "offset": offset, "limit": size})
    return json.loads(read_url(f"{BASE}exerciseinfo/?{query}"))


def source_media(row, kind):
    return [
        asset for asset in row[kind]
        if asset.get("license") in LICENSES
        and (author := asset.get("license_author", "").strip())
        and author.lower() not in EXCLUDE
        and not asset.get("is_ai_generated")
    ]


def movement(name, area):
    if re.search(r"\b(plank|hang|hold)\b", name):
        return "Core"
    if re.search(r"\b(pull[ -]?ups?|chin[ -]?ups?|pull[ -]?downs?)\b", name):
        return "Vertical pull"
    if re.search(r"\b(rows?|rowing)\b", name):
        return "Row"
    if re.search(r"\b(shoulder press|overhead press|military press|pike push)\b", name):
        return "Vertical push"
    if area == "Chest" or re.search(r"\b(push[ -]?ups?|bench press|chest press)\b", name):
        return "Horizontal push"
    if re.search(r"\b(squats?|lunges?|step[ -]?ups?|leg press|leg extension)\b", name):
        return "Squat"
    if re.search(r"\b(deadlifts?|bridge|hip thrust|leg curls?|good morning|swings?)\b", name):
        return "Hinge"
    if area == "Abs":
        return "Core"
    return "Accessory"


def station(name):
    if "leg press" in name:
        return "Leg press machine"
    if "leg curl" in name:
        return "Leg curl machine"
    if "leg extension" in name:
        return "Leg extension machine"
    if "shoulder press" in name:
        return "Shoulder press machine"
    if "chest press" in name:
        return "Chest press machine"
    if re.search(r"pull[ -]?down", name):
        return "Lat pulldown machine"
    return "Other machine"


def convert_entry(row):
    if row["id"] == 1551:
        return  # Bundled as a Gymcraft original with the same stable ID.
    translation = next((item for item in row["translations"] if item["language"] == 2), None)
    if not translation:
        return
    name = translation["name"].strip()
    if re.search(r"\(custom\)|\bor trx\b", name, re.I):
        return
    area = row["category"]["name"]
    directions = Instructions(translation.get("description", "")).paragraphs()[:9]
    gear = list(dict.fromkeys(EQUIPMENT.get(item["name"], item["name"]) for item in row["equipment"]))
    if not gear:
        if re.search(r"push[ -]?up|plank|bodyweight|floor crunch|jumping jack", name, re.I):
            gear = ["Bodyweight"]
        else:
            gear = [station(name.lower())]
    pattern = movement(name.lower(), area)
    tracking = "weighted"
    if re.search(r"\b(plank|dead hang|isometric hold|wall sit)\b", name, re.I):
        tracking = "timed"
    elif re.search(r"assist", name, re.I) and "Resistance band" not in gear:
        tracking = "assisted"
    elif "Resistance band" in gear:
        tracking = "band"
    elif set(gear) <= {"Bodyweight", "Bench", "Incline bench", "Pull-up bar", "Stability ball"}:
        tracking = "reps"
    is_curated = row["id"] in OVERRIDES
    if is_curated:
        name, gear, pattern, tracking, directions = OVERRIDES[row["id"]]
    photos, videos = source_media(row, "images"), source_media(row, "videos")
    if not directions or not (photos or videos):
        return
    aliases = [item["alias"] for item in translation.get("aliases", [])]
    aliases.extend({
        475: ["Pullups", "Pull ups"],
        355: ["Lat pull down"], 203: ["Goblet squat"],
    }.get(row["id"], []))
    if translation["name"] != name:
        aliases.append(translation["name"])
    muscles = [item.get("name_en") or item["name"] for item in row["muscles"]]
    text_license = LICENSES.get(translation.get("license"))
    text_authors = list(dict.fromkeys(
        author.strip() for author in [*translation.get("author_history", []),
                                      translation.get("license_author", "")]
        if author and author.strip()
    ))
    attribution = {}
    if not is_curated:
        if not text_license:
            return
        label, link = text_license
        attribution = {"credit": ", ".join(text_authors) or "wger contributors",
                       "license": label, "license_url": link}
    return {
        "id": f"wg-{row['id']}", "name": name, "gear": gear, "pattern": pattern,
        "tracking": tracking, "area": area, "muscles": muscles, "aliases": list(dict.fromkeys(aliases)),
        "level": "Advanced" if re.search(r"weighted|clap|explosive|pistol|archer|one[ -]arm push", name, re.I)
        else "Foundation" if is_curated and row["id"] != 475 else "Standard",
        "directions": directions, "source": f"https://wger.de/api/v2/exerciseinfo/{row['id']}/",
        **attribution,
    }, photos, videos


def picture(data, path):
    with Image.open(io.BytesIO(data)) as image:
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((860, 640))
        image.save(path, "WEBP", quality=82, method=5)


def video_file(data, output, poster):
    with tempfile.TemporaryDirectory() as temp:
        source = Path(temp) / "source.mp4"
        source.write_bytes(data)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-i", str(source), "-map", "0:v:0", "-vf",
                        "scale=480:480:force_original_aspect_ratio=decrease:force_divisible_by=2,fps=20",
                        "-threads", "1", "-c:v", "libx264", "-crf", "28", "-preset", "fast",
                        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)], check=True)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-threads", "1", "-ss", "1", "-i", str(output), "-frames:v",
                        "1", "-c:v", "libwebp", "-quality", "78", str(poster)], check=True)


def package(asset, kind, prefix):
    url = asset[kind]
    slug = f"{prefix}-{kind}-{asset['id']}"
    license_name, license_url = LICENSES[asset["license"]]
    info = {"kind": kind, "credit": asset["license_author"].strip(), "source": url,
            "license": license_name, "license_url": license_url}
    if kind == "image":
        path = DEST / f"{slug}.webp"
        if not path.exists():
            picture(read_url(url), path)
    else:
        path = DEST / f"{slug}.mp4"
        poster = DEST / f"{slug}.webp"
        if not path.exists() or not poster.exists():
            video_file(read_url(url), path, poster)
        if not poster.exists():
            raise ValueError("Missing video poster")
        info["poster"] = poster.name
    return {**info, "file": path.name}


def save_entry(candidate):
    entry, photos, videos = candidate
    photos = sorted(photos, key=lambda item: item["id"])
    videos = sorted(videos, key=lambda item: item.get("size", 0))
    # Prefer a full rep for the preset machine movements, then paired positions.
    paired = next(([asset for asset in photos if asset["license_author"] == photo["license_author"]][:2]
                   for photo in photos
                   if sum(asset["license_author"] == photo["license_author"] for asset in photos) >= 2), [])
    if videos and (not paired or entry["gear"][0].endswith("machine")):
        options = [("video", videos[:1]), ("image", paired or photos[:1])]
    else:
        options = [("image", paired or photos[:1]), ("video", videos[:1])]
    for kind, assets in options:
        if not assets:
            continue
        try:
            entry["media"] = [package(asset, kind, entry["id"]) for asset in assets]
            return entry
        except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
            print(f"Media retry needed for {entry['name']}: {error}", flush=True)
    print(f"Omitted {entry['name']}: no bundled demo", flush=True)


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    first = page()
    size = len(first["results"])
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        pages = [first, *pool.map(page, range(size, first["count"], size))]
    candidates = {}
    for row in (row for batch in pages for row in batch["results"]):
        if result := convert_entry(row):
            entry = result[0]
            key = re.sub(r"[^a-z0-9]", "", entry["name"].lower())
            if key not in candidates or row["id"] in OVERRIDES:
                candidates[key] = result
    print(f"Validated metadata for {len(candidates)} exercise candidates", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        entries = [entry for entry in pool.map(save_entry, candidates.values()) if entry]
    entries.sort(key=lambda row: row["name"].casefold())
    (ROOT / "gymcraft" / "catalog.json").write_text(
        json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Bundled {len(entries)} exercises", flush=True)


if __name__ == "__main__":
    main()
