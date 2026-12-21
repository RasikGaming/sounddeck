"""Zero-CDN hex-color animated banners, GIF emojis, and monochrome icon generator."""
import os
import json
import math
import hashlib
import argparse
from PIL import Image, ImageDraw, ImageFilter


def parse_hex(val: str) -> tuple[int, int, int]:
    c = val.strip().lstrip("#").replace("0x", "")
    if len(c) != 6:
        raise ValueError(f"Expected 6-digit hex color, got: {val}")
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def lerp_rgb(c1, c2, t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def save_rgba_gif(rgba_frames, path: str, duration: int = 65):
    pal = []
    for im in rgba_frames:
        a = im.getchannel("A")
        rgb = im.convert("RGB").quantize(colors=255, method=Image.Quantize.MEDIANCUT)
        rgb.paste(255, Image.eval(a, lambda x: 255 if x <= 64 else 0))
        pal.append(rgb)
    pal[0].save(path, save_all=True, append_images=pal[1:], duration=duration, loop=0, transparency=255, disposal=2, optimize=False)



def generate_banner_only(hex_color: str, out_gif_path: str):
    """Fast ~180ms generator for per-guild custom accent animated equalizer GIFs."""
    hi = parse_hex(hex_color)
    lo = tuple(max(18, int(c * 0.45)) for c in hi)
    bg = tuple(max(6, int(c * 0.06)) for c in hi)
    os.makedirs(os.path.dirname(os.path.abspath(out_gif_path)), exist_ok=True)
    W, H, BARS, FRAMES = 600, 28, 46, 20
    frames = []
    for f in range(FRAMES):
        ph = 2.0 * math.pi * f / FRAMES
        base = Image.new("RGB", (W, H), bg)
        gl = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        gd, bd = ImageDraw.Draw(gl), ImageDraw.Draw(base)
        bd.line([(0, 0), (W, 0)], fill=tuple(min(255, c + 18) for c in bg))
        step = (W - 36) / BARS
        bw = max(4, int(step * 0.56))
        amps = []
        for i in range(BARS):
            n = (i / (BARS - 1)) * 2.0 - 1.0
            env = 0.42 + 0.58 * math.cos(n * math.pi * 0.5) ** 1.3
            amp = max(0.14, min(1.0, (0.62 * (0.5 + 0.5 * math.sin(ph + i * 0.48)) + 0.38 * (0.5 + 0.5 * math.cos(ph * 2.0 - i * 0.85))) * env))
            amps.append(amp)
            bh = max(4, int(amp * (H - 8)))
            x0, y0 = int(18 + i * step), (H - bh) // 2
            gd.rounded_rectangle([x0 - 1, y0 - 1, x0 + bw + 1, y0 + bh + 1], radius=3, fill=hi + (135,))
        comp = Image.alpha_composite(base.convert("RGBA"), gl.filter(ImageFilter.GaussianBlur(3.0))).convert("RGB")
        cd = ImageDraw.Draw(comp)
        for i, amp in enumerate(amps):
            bh = max(4, int(amp * (H - 8)))
            x0, y0 = int(18 + i * step), (H - bh) // 2
            cd.rounded_rectangle([x0, y0, x0 + bw, y0 + bh], radius=2, fill=lerp_rgb(lo, hi, amp))
        frames.append(comp.quantize(colors=64, method=Image.Quantize.MEDIANCUT))
    frames[0].save(out_gif_path, save_all=True, append_images=frames[1:], duration=55, loop=0, optimize=True)



def generate_color_pack(hex_color: str, base_dir: str) -> dict[str, str]:
    """Generate banner + eq + knob + loader in a custom hex color."""
    hex_u = hex_color.strip().lstrip("#").upper()
    hi = parse_hex(hex_u)
    lo = tuple(max(18, int(c * 0.45)) for c in hi)
    os.makedirs(os.path.join(base_dir, "emojis"), exist_ok=True)
    banner_p = os.path.join(base_dir, f"eq-{hex_u}.gif")
    eq_p = os.path.join(base_dir, "emojis", f"eq_{hex_u}.gif")
    knob_p = os.path.join(base_dir, "emojis", f"knob_{hex_u}.png")
    load_p = os.path.join(base_dir, "emojis", f"load_{hex_u}.gif")
    if not os.path.isfile(banner_p):
        generate_banner_only(hex_u, banner_p)
    if not os.path.isfile(eq_p):
        eq_f = []
        for f in range(16):
            ph = 2.0 * math.pi * f / 16
            img = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            for idx in range(5):
                amp = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(ph + idx * 1.25))
                bh = int(amp * 94)
                d.rounded_rectangle([14 + idx * 21, 112 - bh, 28 + idx * 21, 112], radius=6, fill=lerp_rgb(lo, hi, amp) + (255,))
            eq_f.append(img)
        save_rgba_gif(eq_f, eq_p, duration=65)
    if not os.path.isfile(load_p):
        ld_f = []
        for f in range(16):
            deg = f * (360 / 16)
            big = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
            d = ImageDraw.Draw(big)
            d.arc([28, 28, 228, 228], 0, 360, fill=lo + (85,), width=22)
            d.arc([28, 28, 228, 228], deg, deg + 115, fill=hi + (255,), width=22)
            ld_f.append(big.resize((128, 128), Image.Resampling.LANCZOS))
        save_rgba_gif(ld_f, load_p, duration=55)
    if not os.path.isfile(knob_p):
        core = lerp_rgb(hi, (255, 255, 255), 0.72)
        kg = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
        ImageDraw.Draw(kg).ellipse([108, 108, 404, 404], fill=hi + (210,))
        kg = kg.filter(ImageFilter.GaussianBlur(46))
        kd = ImageDraw.Draw(kg)
        kd.ellipse([156, 156, 356, 356], fill=hi + (255,))
        kd.ellipse([204, 204, 308, 308], fill=core + (255,))
        kg.resize((128, 128), Image.Resampling.LANCZOS).save(knob_p)
    paused_p = os.path.join(base_dir, f"paused-{hex_u}.png")
    if not os.path.isfile(paused_p):
        bg = tuple(max(6, int(c * 0.06)) for c in hi)
        pm = Image.new("RGB", (600, 28), bg)
        pd = ImageDraw.Draw(pm)
        for i in range(46):
            x0 = int(18 + i * ((600 - 36) / 46))
            pd.rounded_rectangle([x0, 12, x0 + 6, 16], radius=2, fill=lo)
        pm.save(paused_p, optimize=True)
    return {"banner": banner_p, "paused": paused_p, "eq_live": eq_p, "knob": knob_p, "loading": load_p}


def generate_theme(theme: str, hex_color: str, out_dir: str):
    hi = parse_hex(hex_color)
    lo = tuple(max(18, int(c * 0.45)) for c in hi)
    bg = tuple(max(6, int(c * 0.06)) for c in hi)
    emo = os.path.join(out_dir, "emojis")
    os.makedirs(emo, exist_ok=True)
    W, H, BARS, FRAMES = 600, 28, 46, 24
    frames = []
    for f in range(FRAMES):
        ph = 2.0 * math.pi * f / FRAMES
        base = Image.new("RGB", (W, H), bg)
        gl = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        gd, bd = ImageDraw.Draw(gl), ImageDraw.Draw(base)
        bd.line([(0, 0), (W, 0)], fill=tuple(min(255, c + 18) for c in bg))
        step = (W - 36) / BARS
        bw = max(4, int(step * 0.56))
        amps = []
        for i in range(BARS):
            n = (i / (BARS - 1)) * 2.0 - 1.0
            env = 0.42 + 0.58 * math.cos(n * math.pi * 0.5) ** 1.3
            amp = max(0.14, min(1.0, (0.62 * (0.5 + 0.5 * math.sin(ph + i * 0.48)) + 0.38 * (0.5 + 0.5 * math.cos(ph * 2.0 - i * 0.85))) * env))
            amps.append(amp)
            bh = max(4, int(amp * (H - 8)))
            x0, y0 = int(18 + i * step), (H - bh) // 2
            gd.rounded_rectangle([x0 - 1, y0 - 1, x0 + bw + 1, y0 + bh + 1], radius=3, fill=hi + (135,))
        comp = Image.alpha_composite(base.convert("RGBA"), gl.filter(ImageFilter.GaussianBlur(3.0))).convert("RGB")
        cd = ImageDraw.Draw(comp)
        for i, amp in enumerate(amps):
            bh = max(4, int(amp * (H - 8)))
            x0, y0 = int(18 + i * step), (H - bh) // 2
            cd.rounded_rectangle([x0, y0, x0 + bw, y0 + bh], radius=2, fill=lerp_rgb(lo, hi, amp))
        frames.append(comp.quantize(colors=64, method=Image.Quantize.MEDIANCUT))
    frames[0].save(os.path.join(out_dir, f"eq-{theme}.gif"), save_all=True, append_images=frames[1:], duration=55, loop=0, optimize=True)
    paused = Image.new("RGB", (W, H), bg)
    pd = ImageDraw.Draw(paused)
    for i in range(BARS):
        x0 = int(18 + i * ((W - 36) / BARS))
        pd.rounded_rectangle([x0, H // 2 - 2, x0 + 6, H // 2 + 2], radius=2, fill=lo)
    paused.save(os.path.join(out_dir, f"paused-{theme}.png"), optimize=True)

    eq_frames = []
    for f in range(16):
        ph = 2.0 * math.pi * f / 16
        img = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        for idx in range(5):
            amp = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(ph + idx * 1.25))
            bh = int(amp * 94)
            x0 = 14 + idx * 21
            d.rounded_rectangle([x0, 112 - bh, x0 + 14, 112], radius=6, fill=lerp_rgb(lo, hi, amp) + (255,))
        eq_frames.append(img)
    save_rgba_gif(eq_frames, os.path.join(emo, f"eq_{theme}.gif"), duration=65)

    ld_frames = []
    for f in range(16):
        deg = f * (360 / 16)
        big = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        d = ImageDraw.Draw(big)
        d.arc([28, 28, 228, 228], 0, 360, fill=lo + (85,), width=22)
        d.arc([28, 28, 228, 228], deg, deg + 115, fill=hi + (255,), width=22)
        ld_frames.append(big.resize((128, 128), Image.Resampling.LANCZOS))
    save_rgba_gif(ld_frames, os.path.join(emo, f"load_{theme}.gif"), duration=55)

    knob_core = lerp_rgb(hi, (255, 255, 255), 0.72)
    kglow = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    kgd = ImageDraw.Draw(kglow)
    kgd.ellipse([108, 108, 404, 404], fill=hi + (210,))
    kglow = kglow.filter(ImageFilter.GaussianBlur(46))
    kcd = ImageDraw.Draw(kglow)
    kcd.ellipse([156, 156, 356, 356], fill=hi + (255,))
    kcd.ellipse([204, 204, 308, 308], fill=knob_core + (255,))
    kglow.resize((128, 128), Image.Resampling.LANCZOS).save(os.path.join(emo, f"knob_{theme}.png"))

    # Universal monochrome white EQ & scrub knob (used automatically when a guild overrides accent_color)
    meq = []
    for f in range(16):
        ph = 2.0 * math.pi * f / 16
        img = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        for idx in range(5):
            amp = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(ph + idx * 1.25))
            bh = int(amp * 94)
            col = lerp_rgb((160, 168, 182), (245, 248, 255), amp) + (255,)
            d.rounded_rectangle([14 + idx * 21, 112 - bh, 28 + idx * 21, 112], radius=6, fill=col)
        meq.append(img)
    save_rgba_gif(meq, os.path.join(emo, "eq_mono.gif"), duration=65)

    mk = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    mkd = ImageDraw.Draw(mk)
    mkd.ellipse([114, 114, 398, 398], fill=(225, 232, 245, 195))
    mk = mk.filter(ImageFilter.GaussianBlur(42))
    mkc = ImageDraw.Draw(mk)
    mkc.ellipse([158, 158, 354, 354], fill=(225, 232, 245, 255))
    mkc.ellipse([204, 204, 308, 308], fill=(255, 255, 255, 255))
    mk.resize((128, 128), Image.Resampling.LANCZOS).save(os.path.join(emo, "knob_mono.png"))

    WHT, DIM, RED = (242, 245, 250, 255), (180, 188, 200, 185), (255, 58, 86, 255)

    def make_icon(fname, draw_fn):
        big = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
        draw_fn(ImageDraw.Draw(big))
        big.resize((128, 128), Image.Resampling.LANCZOS).save(os.path.join(emo, fname))

    def draw_heart(d, fill_col, outline_only=False):
        pts = [
            (256 + 16 * (math.sin(2 * math.pi * k / 120) ** 3) * 11.2,
             268 - (13 * math.cos(2 * math.pi * k / 120) - 5 * math.cos(4 * math.pi * k / 120) - 2 * math.cos(6 * math.pi * k / 120) - math.cos(8 * math.pi * k / 120)) * 11.2)
            for k in range(120)
        ]
        if outline_only:
            d.line(pts + [pts[0]], fill=fill_col, width=30, joint="curve")
        else:
            d.polygon(pts, fill=fill_col)

    def draw_cpu(d):
        d.rounded_rectangle([136, 136, 376, 376], radius=34, outline=WHT, width=28)
        d.rounded_rectangle([198, 198, 314, 314], radius=18, fill=WHT)
        for pos in (184, 244, 304):
            d.rounded_rectangle([pos, 72, pos + 24, 134], radius=10, fill=WHT)
            d.rounded_rectangle([pos, 378, pos + 24, 440], radius=10, fill=WHT)
            d.rounded_rectangle([72, pos, 134, pos + 24], radius=10, fill=WHT)
            d.rounded_rectangle([378, pos, 440, pos + 24], radius=10, fill=WHT)

    def draw_ram(d):
        d.rounded_rectangle([72, 152, 440, 332], radius=26, outline=WHT, width=26)
        for x in (116, 200, 284, 368):
            d.rounded_rectangle([x, 196, x + 46, 284], radius=10, fill=WHT)
        for x in range(106, 406, 38):
            d.rounded_rectangle([x, 336, x + 20, 378], radius=6, fill=DIM)

    make_icon("btn_prev.png", lambda d: (d.rounded_rectangle([96, 118, 152, 394], radius=22, fill=WHT), d.polygon([(178, 256), (402, 118), (402, 394)], fill=WHT)))
    make_icon("btn_skip.png", lambda d: (d.polygon([(110, 118), (334, 256), (110, 394)], fill=WHT), d.rounded_rectangle([360, 118, 416, 394], radius=22, fill=WHT)))
    make_icon("btn_play.png", lambda d: d.polygon([(148, 104), (408, 256), (148, 408)], fill=WHT))
    make_icon("btn_pause.png", lambda d: (d.rounded_rectangle([136, 108, 224, 404], radius=32, fill=WHT), d.rounded_rectangle([288, 108, 376, 404], radius=32, fill=WHT)))
    make_icon("btn_stop.png", lambda d: d.rounded_rectangle([124, 124, 388, 388], radius=48, fill=WHT))
    make_icon("btn_like_off.png", lambda d: draw_heart(d, WHT, True))
    make_icon("btn_like_on.png", lambda d: draw_heart(d, RED, False))
    make_icon("btn_queue.png", lambda d: (d.rounded_rectangle([96, 126, 416, 174], radius=22, fill=WHT), d.rounded_rectangle([96, 232, 416, 280], radius=22, fill=WHT), d.rounded_rectangle([96, 338, 320, 386], radius=22, fill=WHT)))
    make_icon("btn_logs.png", lambda d: (d.rounded_rectangle([104, 270, 176, 404], radius=22, fill=WHT), d.rounded_rectangle([220, 134, 292, 404], radius=22, fill=WHT), d.rounded_rectangle([336, 206, 408, 404], radius=22, fill=WHT)))
    make_icon("btn_loop.png", lambda d: (d.arc([96, 120, 416, 392], 195, 345, fill=WHT, width=34), d.polygon([(392, 130), (434, 204), (350, 200)], fill=WHT), d.arc([96, 120, 416, 392], 15, 165, fill=WHT, width=34), d.polygon([(120, 382), (78, 308), (162, 312)], fill=WHT)))
    make_icon("btn_shuffle.png", lambda d: (d.line([(96, 344), (204, 344), (312, 168), (402, 168)], fill=WHT, width=32, joint="curve"), d.line([(96, 168), (204, 168), (312, 344), (402, 344)], fill=WHT, width=32, joint="curve"), d.polygon([(368, 122), (436, 168), (368, 214)], fill=WHT), d.polygon([(368, 298), (436, 344), (368, 390)], fill=WHT)))
    make_icon("btn_autoplay.png", lambda d: (d.ellipse([96, 172, 266, 342], outline=WHT, width=32), d.ellipse([246, 172, 416, 342], outline=WHT, width=32)))
    make_icon("ico_vol.png", lambda d: (d.polygon([(82, 204), (174, 204), (272, 122), (272, 390), (174, 308), (82, 308)], fill=WHT), d.arc([246, 170, 366, 342], 308, 52, fill=WHT, width=30), d.arc([272, 114, 434, 398], 308, 52, fill=WHT, width=30)))
    make_icon("ico_mute.png", lambda d: (d.polygon([(78, 204), (168, 204), (264, 122), (264, 390), (168, 308), (78, 308)], fill=DIM), d.line([(312, 190), (424, 322)], fill=RED, width=34), d.line([(424, 190), (312, 322)], fill=RED, width=34)))
    make_icon("ico_dsp.png", lambda d: (d.rounded_rectangle([126, 92, 158, 420], radius=16, fill=DIM), d.rounded_rectangle([240, 92, 272, 420], radius=16, fill=DIM), d.rounded_rectangle([354, 92, 386, 420], radius=16, fill=DIM), d.rounded_rectangle([96, 144, 188, 212], radius=24, fill=WHT), d.rounded_rectangle([210, 294, 302, 362], radius=24, fill=WHT), d.rounded_rectangle([324, 188, 416, 256], radius=24, fill=WHT)))
    make_icon("ico_user.png", lambda d: (d.ellipse([178, 86, 334, 242], fill=WHT), d.pieslice([96, 266, 416, 512], 180, 360, fill=WHT)))
    make_icon("ico_lyrics.png", lambda d: (d.rounded_rectangle([194, 78, 318, 276], radius=62, fill=WHT), d.arc([132, 166, 380, 344], 0, 180, fill=WHT, width=28), d.rounded_rectangle([242, 338, 270, 424], radius=12, fill=WHT), d.rounded_rectangle([176, 404, 336, 436], radius=16, fill=WHT)))
    make_icon("ico_cpu.png", draw_cpu)
    make_icon("ico_ram.png", draw_ram)
    make_icon("ico_net.png", lambda d: (d.arc([76, 108, 436, 468], 222, 318, fill=WHT, width=30), d.arc([136, 168, 376, 408], 222, 318, fill=WHT, width=30), d.arc([196, 228, 316, 348], 222, 318, fill=WHT, width=30), d.ellipse([224, 342, 288, 406], fill=WHT)))
    make_icon("ico_clock.png", lambda d: (d.ellipse([86, 86, 426, 426], outline=WHT, width=30), d.line([(256, 256), (256, 150)], fill=WHT, width=30), d.line([(256, 256), (338, 294)], fill=WHT, width=30), d.ellipse([236, 236, 276, 276], fill=WHT)))
    make_icon("ico_trash.png", lambda d: (d.rounded_rectangle([196, 82, 316, 118], radius=16, fill=WHT), d.rounded_rectangle([104, 126, 408, 162], radius=18, fill=WHT), d.rounded_rectangle([136, 178, 376, 428], radius=28, outline=WHT, width=28), d.rounded_rectangle([204, 224, 232, 376], radius=12, fill=WHT), d.rounded_rectangle([280, 224, 308, 376], radius=12, fill=WHT)))
    make_icon("ico_fire.png", lambda d: d.polygon([(256, 68), (304, 208), (444, 256), (304, 304), (256, 444), (208, 304), (68, 256), (208, 208)], fill=WHT))
    make_icon("ico_pg_prev.png", lambda d: d.line([(322, 112), (174, 256), (322, 400)], fill=WHT, width=42, joint="curve"))
    make_icon("ico_pg_next.png", lambda d: d.line([(190, 112), (338, 256), (190, 400)], fill=WHT, width=42, joint="curve"))

    mp = os.path.join(out_dir, "emoji_manifest.json")
    manifest = json.load(open(mp, "r", encoding="utf-8")) if os.path.isfile(mp) else {}
    hashes = {fn: sha256_file(os.path.join(emo, fn)) for fn in sorted(os.listdir(emo))}
    manifest[theme] = {"color": f"#{hex_color.lstrip('#')}", "files": hashes}
    with open(mp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    print(f"Generated theme '{theme}' (#{hex_color.lstrip('#')}) -> {out_dir} ({len(hashes)} icons + eq-{theme}.gif)")


def main():
    ap = argparse.ArgumentParser(description="Generate zero-CDN SoundDeck theme assets.")
    ap.add_argument("--color", default="#00E5FF")
    ap.add_argument("--theme", default="sounddeck")
    ap.add_argument("--out", default="assets")
    args = ap.parse_args()
    generate_theme(args.theme.strip().lower(), args.color.strip(), args.out)


if __name__ == "__main__":
    main()
