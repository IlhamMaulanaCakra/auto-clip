"""
Generates built-in royalty-free SFX (.wav), default reactive PNGtuber avatars,
and meme visual overlays (.png) so the auto-clipper works out of the box.
"""

import os
import math
import numpy as np
from scipy.io import wavfile
from PIL import Image, ImageDraw, ImageFont, ImageFilter

SAMPLE_RATE = 44100


def _save_wav(path: str, audio: np.ndarray):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    peak = np.max(np.abs(audio))
    if peak > 0:
        audio = audio / peak * 0.88
    pcm = np.clip(audio * 32767, -32768, 32767).astype(np.int16)
    wavfile.write(path, SAMPLE_RATE, pcm)


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    candidates = [
        r"C:\Windows\Fonts\impact.ttf",
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\calibrib.ttf",
    ]
    for fp in candidates:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def generate_sfx(sfx_dir: str):
    os.makedirs(sfx_dir, exist_ok=True)

    # 1. Vine Boom style sub-bass impact
    boom_path = os.path.join(sfx_dir, "vine_boom.wav")
    if not os.path.exists(boom_path):
        dur = 1.15
        t = np.linspace(0, dur, int(SAMPLE_RATE * dur), endpoint=False)
        freq = 95.0 * np.exp(-3.2 * t) + 36.0
        phase = 2 * np.pi * np.cumsum(freq) / SAMPLE_RATE
        sub = np.sin(phase) * np.exp(-2.6 * t)
        punch = np.sin(2 * np.pi * 160 * t) * np.exp(-22.0 * t) * 0.7
        noise = np.random.default_rng(42).normal(0, 1, len(t)) * np.exp(-35.0 * t) * 0.25
        audio = np.tanh((sub + punch + noise) * 2.2)
        _save_wav(boom_path, audio)

    # 2. Fast transition whoosh
    whoosh_path = os.path.join(sfx_dir, "whoosh.wav")
    if not os.path.exists(whoosh_path):
        dur = 0.38
        t = np.linspace(0, dur, int(SAMPLE_RATE * dur), endpoint=False)
        rng = np.random.default_rng(7)
        noise = rng.normal(0, 1, len(t))
        env = np.sin(np.pi * (t / dur)) ** 2.2
        sweep = np.sin(2 * np.pi * (180 + 900 * (t / dur) ** 2) * t) * 0.35
        # Simple moving-average lowpass feel
        kernel = np.ones(18) / 18
        filtered = np.convolve(noise, kernel, mode="same")
        _save_wav(whoosh_path, (filtered * 1.4 + sweep) * env)

    # 3. Dramatic fail / WASTED low bell thud
    bell_path = os.path.join(sfx_dir, "wasted_hit.wav")
    if not os.path.exists(bell_path):
        dur = 1.5
        t = np.linspace(0, dur, int(SAMPLE_RATE * dur), endpoint=False)
        hit = (
            np.sin(2 * np.pi * 110 * t) * np.exp(-2.2 * t)
            + 0.6 * np.sin(2 * np.pi * 220 * t) * np.exp(-3.5 * t)
            + 0.35 * np.sin(2 * np.pi * 329.6 * t) * np.exp(-4.5 * t)
            + 0.5 * np.sin(2 * np.pi * 55 * t) * np.exp(-1.8 * t)
        )
        transient = np.random.default_rng(99).normal(0, 1, len(t)) * np.exp(-40 * t) * 0.5
        _save_wav(bell_path, np.tanh((hit + transient) * 1.6))

    # 4. Crisp pop for meme badge / caption highlight
    pop_path = os.path.join(sfx_dir, "pop.wav")
    if not os.path.exists(pop_path):
        dur = 0.14
        t = np.linspace(0, dur, int(SAMPLE_RATE * dur), endpoint=False)
        freq = 320 + 650 * (t / dur)
        phase = 2 * np.pi * np.cumsum(freq) / SAMPLE_RATE
        pop = np.sin(phase) * np.exp(-24.0 * t)
        _save_wav(pop_path, pop)

    # 5. Record scratch / freeze moment
    scratch_path = os.path.join(sfx_dir, "record_scratch.wav")
    if not os.path.exists(scratch_path):
        dur = 0.42
        t = np.linspace(0, dur, int(SAMPLE_RATE * dur), endpoint=False)
        freq = 950 - 780 * np.abs(np.sin(2 * np.pi * 5.5 * t))
        phase = 2 * np.pi * np.cumsum(freq) / SAMPLE_RATE
        grit = np.sign(np.sin(phase)) * 0.5 + np.sin(phase * 1.7) * 0.5
        env = np.exp(-3.5 * t)
        _save_wav(scratch_path, grit * env)

    # 6. Hype / Mission Passed chime
    win_path = os.path.join(sfx_dir, "level_up.wav")
    if not os.path.exists(win_path):
        notes = [523.25, 659.25, 783.99, 1046.50]  # C5 E5 G5 C6
        parts = []
        for idx, f in enumerate(notes):
            ndur = 0.12 if idx < 3 else 0.45
            nt = np.linspace(0, ndur, int(SAMPLE_RATE * ndur), endpoint=False)
            wave = (
                np.sin(2 * np.pi * f * nt)
                + 0.35 * np.sin(2 * np.pi * f * 2 * nt)
                + 0.2 * np.sign(np.sin(2 * np.pi * f * nt))
            ) * np.exp(-4.5 * nt)
            parts.append(wave)
        _save_wav(win_path, np.concatenate(parts))


def _draw_avatar(path: str, talking: bool):
    size = 420
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Outer glow ring when talking
    if talking:
        glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gd.ellipse((18, 18, size - 18, size - 18), outline=(57, 255, 20, 220), width=14)
        glow = glow.filter(ImageFilter.GaussianBlur(8))
        img = Image.alpha_composite(img, glow)
        d = ImageDraw.Draw(img)

    # Circular dark backdrop badge
    d.ellipse((34, 34, size - 34, size - 34), fill=(22, 25, 38, 235), outline=(99, 102, 241, 255), width=8)

    # Shoulders / hoodie
    d.pieslice((75, 255, size - 75, 455), start=180, end=360, fill=(79, 70, 229, 255), outline=(15, 23, 42, 255), width=6)
    # Hoodie drawstrings
    d.line((182, 295, 182, 345), fill=(226, 232, 240, 255), width=6)
    d.line((238, 295, 238, 345), fill=(226, 232, 240, 255), width=6)

    # Headband (headset)
    d.arc((92, 74, size - 92, 285), start=180, end=360, fill=(30, 41, 59, 255), width=20)
    d.arc((98, 80, size - 98, 280), start=185, end=355, fill=(56, 189, 248, 255), width=6)

    # Head
    d.ellipse((118, 108, size - 118, 292), fill=(255, 220, 185, 255), outline=(15, 23, 42, 255), width=6)

    # Hair tuft
    d.polygon([(130, 145), (165, 92), (215, 112), (255, 88), (290, 145), (210, 132)], fill=(30, 41, 59, 255))

    # Ear cups
    d.rounded_rectangle((86, 168, 124, 242), radius=14, fill=(15, 23, 42, 255), outline=(56, 189, 248, 255), width=4)
    d.rounded_rectangle((size - 124, 168, size - 86, 242), radius=14, fill=(15, 23, 42, 255), outline=(56, 189, 248, 255), width=4)

    # Eyes
    if talking:
        # Excited happy eyes
        d.ellipse((156, 172, 184, 204), fill=(15, 23, 42, 255))
        d.ellipse((236, 172, 264, 204), fill=(15, 23, 42, 255))
        d.ellipse((164, 177, 175, 188), fill=(255, 255, 255, 255))
        d.ellipse((244, 177, 255, 188), fill=(255, 255, 255, 255))
    else:
        d.ellipse((158, 176, 182, 202), fill=(15, 23, 42, 255))
        d.ellipse((238, 176, 262, 202), fill=(15, 23, 42, 255))
        d.ellipse((165, 180, 173, 188), fill=(255, 255, 255, 255))
        d.ellipse((245, 180, 253, 188), fill=(255, 255, 255, 255))

    # Blush cheeks
    d.ellipse((138, 208, 164, 224), fill=(251, 113, 133, 130))
    d.ellipse((256, 208, 282, 224), fill=(251, 113, 133, 130))

    # Mouth
    if talking:
        d.pieslice((178, 214, 242, 268), start=0, end=180, fill=(190, 18, 60, 255), outline=(15, 23, 42, 255), width=5)
        d.pieslice((190, 238, 230, 266), start=0, end=180, fill=(251, 113, 133, 255))
    else:
        d.arc((186, 218, 234, 246), start=10, end=170, fill=(15, 23, 42, 255), width=6)

    # Boom mic
    d.line((106, 226, 172, 256), fill=(51, 65, 85, 255), width=7)
    mic_color = (57, 255, 20, 255) if talking else (148, 163, 184, 255)
    d.ellipse((165, 247, 185, 265), fill=mic_color, outline=(15, 23, 42, 255), width=3)

    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path)


def generate_memes(meme_dir: str):
    os.makedirs(meme_dir, exist_ok=True)

    # 1. GTA-style WASTED banner (720x260)
    wasted_path = os.path.join(meme_dir, "wasted.png")
    if not os.path.exists(wasted_path):
        w, h = 720, 240
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rectangle((0, 45, w, 195), fill=(0, 0, 0, 185))
        font = _load_font(104, bold=True)
        txt = "WASTED"
        bbox = d.textbbox((0, 0), txt, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        tx, ty = (w - tw) // 2, (h - th) // 2 - 12
        d.text((tx, ty), txt, font=font, fill=(220, 38, 38, 255), stroke_width=8, stroke_fill=(0, 0, 0, 255))
        img.save(wasted_path)

    # 2. GTA-style MISSION PASSED / RESPECT + (720x250)
    passed_path = os.path.join(meme_dir, "mission_passed.png")
    if not os.path.exists(passed_path):
        w, h = 720, 250
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rectangle((0, 30, w, 220), fill=(0, 0, 0, 170))
        f1 = _load_font(68, bold=True)
        f2 = _load_font(48, bold=True)
        t1, t2 = "MISSION PASSED!", "RESPECT +"
        b1 = d.textbbox((0, 0), t1, font=f1)
        b2 = d.textbbox((0, 0), t2, font=f2)
        d.text(((w - (b1[2] - b1[0])) // 2, 48), t1, font=f1, fill=(245, 158, 11, 255), stroke_width=6, stroke_fill=(0, 0, 0, 255))
        d.text(((w - (b2[2] - b2[0])) // 2, 136), t2, font=f2, fill=(255, 255, 255, 255), stroke_width=5, stroke_fill=(0, 0, 0, 255))
        img.save(passed_path)

    # 3. Meme reaction stamp: "BRO WHAT?!" badge
    wtf_path = os.path.join(meme_dir, "bro_what.png")
    if not os.path.exists(wtf_path):
        w, h = 480, 150
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((10, 15, w - 10, h - 15), radius=24, fill=(239, 68, 68, 240), outline=(255, 255, 255, 255), width=6)
        f = _load_font(58, bold=True)
        t = "BRO WHAT?!"
        b = d.textbbox((0, 0), t, font=f)
        d.text(((w - (b[2] - b[0])) // 2, (h - (b[3] - b[1])) // 2 - 8), t, font=f, fill=(255, 255, 255, 255), stroke_width=5, stroke_fill=(0, 0, 0, 255))
        img = img.rotate(-6, expand=True, resample=Image.Resampling.BICUBIC)
        img.save(wtf_path)

    # 4. "WAIT FOR IT..." / Shock "!!" stamp
    shock_path = os.path.join(meme_dir, "shock_stamp.png")
    if not os.path.exists(shock_path):
        w, h = 420, 150
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((10, 15, w - 10, h - 15), radius=24, fill=(250, 204, 21, 245), outline=(0, 0, 0, 255), width=7)
        f = _load_font(62, bold=True)
        t = "NO WAY !!"
        b = d.textbbox((0, 0), t, font=f)
        d.text(((w - (b[2] - b[0])) // 2, (h - (b[3] - b[1])) // 2 - 8), t, font=f, fill=(15, 23, 42, 255), stroke_width=3, stroke_fill=(255, 255, 255, 255))
        img = img.rotate(5, expand=True, resample=Image.Resampling.BICUBIC)
        img.save(shock_path)

    # 5. Classic "LIVE REACTION" meme header bar
    live_path = os.path.join(meme_dir, "live_reaction.png")
    if not os.path.exists(live_path):
        w, h = 500, 110
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((8, 8, w - 8, h - 8), radius=16, fill=(220, 38, 38, 245), outline=(255, 255, 255, 255), width=5)
        d.ellipse((28, 35, 58, 65), fill=(255, 255, 255, 255))
        f = _load_font(44, bold=True)
        d.text((74, 26), "LIVE REACTION", font=f, fill=(255, 255, 255, 255), stroke_width=4, stroke_fill=(0, 0, 0, 255))
        img.save(live_path)


def ensure_all_assets(base_dir: str) -> dict:
    assets_dir = os.path.join(base_dir, "assets")
    sfx_dir = os.path.join(assets_dir, "sfx")
    meme_dir = os.path.join(assets_dir, "memes")
    avatar_dir = os.path.join(assets_dir, "avatars")

    generate_sfx(sfx_dir)
    generate_memes(meme_dir)

    idle_path = os.path.join(avatar_dir, "avatar_idle.png")
    talk_path = os.path.join(avatar_dir, "avatar_talk.png")
    if not os.path.exists(idle_path):
        _draw_avatar(idle_path, talking=False)
    if not os.path.exists(talk_path):
        _draw_avatar(talk_path, talking=True)

    return {
        "sfx_dir": sfx_dir,
        "meme_dir": meme_dir,
        "avatar_idle": idle_path,
        "avatar_talk": talk_path,
    }


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    info = ensure_all_assets(here)
    print("Assets ready:", info)
