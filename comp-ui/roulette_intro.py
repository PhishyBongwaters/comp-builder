#!/usr/bin/env python3
"""Render a roulette-wheel intro: spin through all pool categories,
land on the chosen one, reveal. Output: roulette-intro.mp4 (1280x720)."""
import math
import os
import random
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

CATEGORIES = [
    "cumshot", "oral", "tease", "edging", "titfuck", "fucking",
    "hotwife", "blindfold", "handjob", "facial", "deepthroat",
    "gangbang", "rough", "gloryhole", "rimming", "creampie",
    "squirt", "lesbian", "solo", "anal", "public", "groping",
    "roleplay", "taboo", "milf", "mature", "threesome",
    "massage", "cosplay", "hentai", "footjob", "bondage",
    "shower", "pov", "latina", "ebony", "lingerie", "youngadult",
]
COLORS = [
    (214, 40, 90), (120, 40, 180), (30, 120, 200), (20, 160, 140),
    (230, 140, 30), (190, 30, 50), (90, 60, 200), (30, 170, 90),
]
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
W, H = 1280, 720
FPS = 30
DUR = 9.0
SPIN_END = 7.0


def make_wheel(size=880):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    n = len(CATEGORIES)
    step = 360.0 / n
    font = ImageFont.truetype(FONT, 30)
    for i, cat in enumerate(CATEGORIES):
        start = i * step - 90 - step / 2
        d.pieslice([4, 4, size - 4, size - 4], start, start + step,
                   fill=COLORS[i % len(COLORS)] + (255,),
                   outline=(15, 10, 25, 255), width=3)
    d.ellipse([size / 2 - 95, size / 2 - 95, size / 2 + 95, size / 2 + 95],
              fill=(20, 12, 35, 255), outline=(255, 210, 90, 255), width=5)
    hub = ImageFont.truetype(FONT, 34)
    d.text((size / 2, size / 2), "SPIN", font=hub, anchor="mm",
           fill=(255, 220, 120, 255))
    for i, cat in enumerate(CATEGORIES):
        ang = math.radians(i * step - 90)
        label = Image.new("RGBA", (340, 60), (0, 0, 0, 0))
        ld = ImageDraw.Draw(label)
        ld.text((330, 30), cat.upper(), font=font, anchor="rm",
                fill=(255, 255, 255, 255),
                stroke_width=2, stroke_fill=(0, 0, 0, 255))
        rot = label.rotate(-math.degrees(ang), expand=True,
                           resample=Image.BICUBIC)
        cx = size / 2 + math.cos(ang) * (size / 2 - 185)
        cy = size / 2 + math.sin(ang) * (size / 2 - 185)
        img.alpha_composite(rot, (int(cx - rot.width / 2),
                                  int(cy - rot.height / 2)))
    return img


def ease_out(t):
    return 1 - (1 - t) ** 4


def main():
    landing = sys.argv[1] if len(sys.argv) > 1 else "gangbang"
    idx = CATEGORIES.index(landing)
    step = 360.0 / len(CATEGORIES)
    # pointer at top; wheel rotation (PIL rotate is CCW) so segment idx
    # centre ends at top: segment drawn centred at angle idx*step-90.
    final_rot = idx * step
    total_rot = 360 * 6 + final_rot
    wheel = make_wheel()
    rng = random.Random(7)
    bokeh = [(rng.uniform(0, W), rng.uniform(0, H), rng.uniform(8, 46),
              rng.choice([(255, 90, 170), (170, 90, 255), (255, 180, 90)]))
             for _ in range(70)]
    title_font = ImageFont.truetype(FONT, 54)
    reveal_font = ImageFont.truetype(FONT, 96)
    frames = int(DUR * FPS)
    os.makedirs("/tmp/roulette-frames", exist_ok=True)
    for f in range(frames):
        t = f / FPS
        bg = Image.new("RGB", (W, H), (16, 8, 28))
        bd = ImageDraw.Draw(bg, "RGBA")
        for x, y, r, c in bokeh:
            drift = (t * 14) % (H + 100)
            yy = (y - drift) % (H + 100) - 50
            bd.ellipse([x - r, yy - r, x + r, yy + r], fill=c + (36,))
        if t < SPIN_END:
            rot = total_rot * ease_out(t / SPIN_END)
        else:
            rot = total_rot
        spun = wheel.rotate(rot, resample=Image.BICUBIC)
        scale = 660
        spun = spun.resize((scale, scale), Image.LANCZOS)
        bg.paste(spun, ((W - scale) // 2, (H - scale) // 2 + 26), spun)
        d = ImageDraw.Draw(bg)
        # pointer at top centre
        px = W // 2
        py = (H - scale) // 2 + 26
        d.polygon([(px - 26, py - 6), (px + 26, py - 6), (px, py + 44)],
                  fill=(255, 215, 90), outline=(0, 0, 0))
        if t < SPIN_END - 0.4:
            d.text((W / 2, 44), "CATEGORY ROULETTE", font=title_font,
                   anchor="mm", fill=(255, 220, 240),
                   stroke_width=3, stroke_fill=(60, 0, 60))
        else:
            flash = int(t * 6) % 2 == 0
            d.text((W / 2, 52), landing.upper() + "!", font=reveal_font,
                   anchor="mm",
                   fill=(255, 215, 90) if flash else (255, 120, 200),
                   stroke_width=5, stroke_fill=(40, 0, 50))
        bg.save("/tmp/roulette-frames/f%04d.png" % f)
    # audio: rising ticks then a thump -- synth with ffmpeg
    subprocess.run(
        ["/home/phishy/.local/jellyfin/usr/lib/jellyfin-ffmpeg/ffmpeg", "-y", "-v", "error", "-framerate", str(FPS),
         "-i", "/tmp/roulette-frames/f%04d.png",
         "-f", "lavfi", "-i",
         "aevalsrc='0.25*sin(2*PI*(300+900*t/7)*t)*exp(-0.25*t)':s=44100:d=9",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS),
         "-c:a", "aac", "-shortest",
         "/tmp/roulette-intro.mp4"],
        check=True)
    print("landing", landing, "frames", frames)


if __name__ == "__main__":
    main()
