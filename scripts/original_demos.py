"""Render Gymcraft's original, accessible exercise diagrams as WebP files."""

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "gymcraft" / "static" / "media"
INK = "#202329"
MUTED = "#8a919a"
MARK = "#556770"
BACKGROUND = "#eef0f2"

# Joint positions are side views in a 240 × 165 panel. Repeated positions
# describe joints that stay fixed while the movement is demonstrated.
FIGURES = {
    "air-squat": (
        "Bodyweight squat", ["Bodyweight"], "Squat", "reps", "Legs", ["Quads", "Glutes"],
        ["Stand with your feet around shoulder width apart.",
         "Sit down between your hips with your knees tracking over your toes and your heels grounded.",
         "Push through your feet to return to standing."],
        [((116, 28), (112, 43), (111, 92), (111, 120), (111, 145), (130, 145), (133, 58), (165, 58)),
         ((139, 56), (135, 70), (95, 103), (133, 108), (113, 145), (132, 145), (158, 73), (182, 73))],
    ),
    "split-squat": (
        "Bodyweight split squat", ["Bodyweight"], "Squat", "reps", "Legs", ["Quads", "Glutes"],
        ["Stand in a long staggered stance with your back heel raised.",
         "Bend both knees to lower straight down. Keep your front foot flat.",
         "Press through your front foot to rise. Repeat on both sides."],
        [((116, 30), (116, 45), (112, 87), (137, 116), (154, 145), (171, 145), (126, 69), (118, 88)),
         ((120, 54), (120, 69), (116, 104), (154, 110), (154, 145), (171, 145), (131, 89), (120, 104))],
    ),
    "glute-bridge": (
        "Glute bridge", ["Bodyweight"], "Hinge", "reps", "Legs", ["Glutes", "Hamstrings"],
        ["Lie on your back with your knees bent and feet flat.",
         "Press through your feet and lift your hips until shoulders, hips, and knees align.",
         "Pause briefly, then lower your hips under control."],
        [((45, 135), (68, 136), (118, 139), (149, 101), (177, 145), (193, 145), (91, 145), (114, 145)),
         ((45, 135), (68, 136), (118, 114), (149, 101), (177, 145), (193, 145), (91, 145), (114, 145))],
    ),
    "dead-bug": (
        "Dead bug", ["Bodyweight"], "Core", "reps", "Abs", ["Abs"],
        ["Lie on your back with your arms up and your knees bent above your hips.",
         "Extend the opposite arm and leg toward the floor. Keep your lower back steady.",
         "Return to the start and switch sides."],
        [((48, 135), (69, 135), (121, 138), (124, 92), (165, 94), (170, 106), (74, 99), (74, 71)),
         ((48, 135), (69, 135), (121, 138), (153, 124), (185, 115), (194, 106), (47, 121), (27, 118))],
    ),
    "pushup": (
        "Push-up", ["Bodyweight"], "Horizontal push", "reps", "Chest", ["Chest", "Triceps"],
        ["Place your hands just outside shoulder width and hold a straight line from head to heels.",
         "Bend your elbows back and lower your chest toward the floor with control.",
         "Press the floor away to straighten your arms and return to the starting position."],
        [((155, 77), (142, 91), (103, 110), (70, 126), (39, 145), (30, 145), (143, 119), (145, 145)),
         ((158, 115), (141, 126), (104, 132), (70, 139), (39, 145), (30, 145), (122, 122), (145, 145))],
    ),
    "incline-pushup": (
        "Incline push-up", ["Bench"], "Horizontal push", "reps", "Chest", ["Chest", "Triceps"],
        ["Place your hands on a firm, stable bench and walk your feet back.",
         "Maintain a straight line through your body as you lower your chest toward your hands.",
         "Press into the bench and return to the start."],
        [((153, 58), (142, 72), (105, 99), (73, 122), (43, 145), (32, 145), (150, 84), (165, 99)),
         ((151, 80), (135, 91), (100, 112), (72, 129), (43, 145), (32, 145), (141, 106), (165, 99))],
    ),
    "wall-pushup": (
        "Wall push-up", ["Bodyweight"], "Horizontal push", "reps", "Chest", ["Chest", "Triceps"],
        ["Stand a comfortable step away from a wall and place your palms at chest height.",
         "Bend your elbows and bring your chest toward the wall while keeping your body straight.",
         "Push through your palms to straighten your arms."],
        [((145, 39), (140, 54), (126, 95), (117, 118), (106, 145), (125, 145), (163, 64), (188, 67)),
         ((170, 39), (160, 61), (136, 99), (119, 123), (106, 145), (125, 145), (155, 76), (188, 67))],
    ),
    "band-pullup": (
        "Band-assisted pull-up", ["Pull-up bar", "Resistance band"], "Vertical pull", "band", "Back", ["Lats", "Biceps"],
        ["Loop an undamaged long band securely over the pull-up bar. Use a stable step to place one knee in the loop.",
         "Grab the bar and pull your elbows down until your chin clears the bar.",
         "Lower under control and step back onto the support before removing your knee."],
        [((116, 65), (116, 80), (116, 114), (133, 143), (111, 150), (99, 148), (128, 51), (138, 27)),
         ((116, 18), (116, 38), (116, 77), (133, 111), (111, 120), (99, 118), (142, 58), (138, 27))],
    ),
    "kettlebell-swing": (
        "Two-hand kettlebell swing", ["Kettlebell"], "Hinge", "weighted", "Legs", ["Glutes", "Hamstrings"],
        ["Hold a kettlebell with both hands. Hinge at your hips and guide the bell between your thighs.",
         "Drive your hips forward to stand tall and let the bell float to about chest height.",
         "Let the bell swing back into the next hip hinge and keep the motion controlled."],
        [((150, 60), (135, 75), (92, 106), (117, 117), (107, 145), (127, 145), (120, 102), (97, 127)),
         ((115, 30), (115, 46), (111, 92), (111, 118), (111, 145), (129, 145), (145, 55), (177, 57))],
    ),
}


def render_frame(slug, index, pose):
    image = Image.new("RGB", (480, 330), BACKGROUND)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=21)
    head, shoulder, hip, knee, ankle, foot, elbow, hand = pose

    def line(points, color, width):
        draw.line([(2 * x, 2 * y) for x, y in points], fill=color, width=width, joint="curve")

    def joint(pos, radius, color):
        x, y = pos
        draw.ellipse((2 * x - radius, 2 * y - radius, 2 * x + radius, 2 * y + radius), fill=color)

    if slug == "band-pullup":
        line([(45, 27), (200, 27)], MUTED, 8)
        line([(126, 27), (133, knee[1]), (135, 27)], MARK, 4)
    else:
        line([(19, 149), (220, 149)], "#b9c1c9", 3)
    if slug == "incline-pushup":
        line([(156, 100), (207, 100)], MUTED, 9)
        line([(162, 102), (162, 147)], MUTED, 6)
        line([(202, 102), (202, 147)], MUTED, 6)
    if slug == "wall-pushup":
        line([(189, 27), (189, 149)], MUTED, 8)
    if slug == "split-squat":
        back_knee = (88, 116) if index == 0 else (91, 138)
        line([hip, back_knee, (66, 140), (60, 148)], MUTED, 13)
        joint(back_knee, 7, MUTED)
    if slug == "dead-bug" and index:
        line([hip, (118, 92), (153, 93)], MUTED, 13)
        line([shoulder, (71, 97), (74, 74)], MUTED, 11)

    line([head, shoulder, hip], INK, 17)
    joint(head, 17, INK)
    line([hip, knee, ankle, foot], INK, 15)
    line([shoulder, elbow, hand], INK, 12)
    for loc in (shoulder, hip, knee, ankle, foot, elbow, hand):
        joint(loc, 7, INK)
    if slug == "kettlebell-swing":
        joint((hand[0] + 6, hand[1] + 11), 13, MARK)
        line([hand, (hand[0] + 6, hand[1] + 7)], MARK, 4)
    draw.text((25, 19), ("START", "MOVEMENT")[index], font=font, fill=MARK)
    return image


def main():
    MEDIA.mkdir(parents=True, exist_ok=True)
    entries = []
    for slug, (name, gear, pattern, tracking, area, muscles, directions, poses) in FIGURES.items():
        frames = []
        for index, pose in enumerate(poses):
            filename = f"{slug}-{index + 1}.webp"
            render_frame(slug, index, pose).save(MEDIA / filename, "WEBP", quality=90)
            frames.append({
                "kind": "image", "file": filename, "credit": "Gymcraft",
                "license": "CC0 1.0", "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                "source": "https://github.com/Zer0-Dayy/Gymcraft",
                "alt": f"{name}: {('starting position', 'movement position')[index]}",
            })
        entries.append({
            "id": "wg-1551" if slug == "pushup" else slug,
            "name": name, "gear": gear, "pattern": pattern, "tracking": tracking,
            "area": area, "muscles": muscles,
            "aliases": ["Pushups", "Push ups", "Press-up"] if slug == "pushup" else [],
            "level": "Standard" if slug in {"band-pullup", "kettlebell-swing"} else "Foundation",
            "directions": directions, "source": frames[0]["source"], "media": frames,
        })
    (ROOT / "gymcraft" / "originals.json").write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
