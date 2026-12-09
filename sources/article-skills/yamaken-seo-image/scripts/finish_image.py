#!/usr/bin/env python3
"""yamaken-seo-image 仕上げ用スクリプト（v1.0.0）。Pillow だけで動く。

AIが作った背景・図の上に、実物のロゴ・スクショ・正しい文字を重ねて、指定サイズで書き出す。

型（--mode）:
  fit       画像を指定サイズに切り抜いて合わせる（縦横比は崩さない）
  eyecatch  背景＋公式スクショ（右）＋ロゴ（左上）＋正式名称＋見出し（左下）
  square    正方形の上部にロゴ＋正式名称の帯を置き、図はその下に収める
  shot      スクショの上に、ロゴ＋正式名称（＋小見出し）の帯を付ける

例:
  python3 finish_image.py --mode fit --base gen.png --out a.png --size 1080x1080
  python3 finish_image.py --mode eyecatch --base bg.png --shot shot.png --logo logo.png \
      --name "ケノン（KE-NON）光美容器" --title "安く買うなら" --em "どこ？" --out eye.png
  python3 finish_image.py --mode eyecatch --no-shot --base bg.png --logo logo.png --name "…" --title "…" --out eye.png
  python3 finish_image.py --mode square --base fig.png --logo logo.png --name "…" --out fig.png
  python3 finish_image.py --mode shot --base ss.png --logo logo.png --name "…" --sub "12月のセット内容" --out ss.png

日本語フォント:
  --font で .ttf/.otf/.ttc を指定する。指定がなければ、よくある場所から探す。
  見つからない場合は、Noto Sans JP などのフォントファイルをアップロードして --font に渡す。
"""
import argparse
import glob
import os
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Black.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansJP-Bold.ttf",
    "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "C:/Windows/Fonts/YuGothB.ttc",
    "C:/Windows/Fonts/meiryob.ttc",
]


def find_font(path):
    if path:
        return path
    for p in FONT_CANDIDATES:
        if os.path.exists(p):
            return p
    for pat in ("/usr/share/fonts/**/*CJK*.tt*", "/usr/share/fonts/**/*JP*.tt*", "/mnt/data/*.tt*", "/mnt/data/*.otf"):
        hits = glob.glob(pat, recursive=True)
        if hits:
            return hits[0]
    return None


def font(path, size):
    if not path:
        sys.exit("日本語フォントが見つかりません。Noto Sans JP などをアップロードして --font で指定してください。")
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        sys.exit(f"フォントを開けません：{path}。日本語フォント（Noto Sans JP など）のファイルを --font で指定してください。")


def cover(img, w, h):
    """縦横比を保ったまま、指定サイズを覆うように縮小して中央で切り抜く。"""
    img = img.convert("RGB")
    s = max(w / img.width, h / img.height)
    img = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)
    x, y = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((x, y, x + w, y + h))


def contain(img, w, h):
    """縦横比を保ったまま、指定の枠に収まるように縮小する（拡大はしない）。"""
    s = min(w / img.width, h / img.height, 1.0)
    return img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)


def rounded(img, r):
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, img.width - 1, img.height - 1], r, fill=255)
    out = Image.new("RGBA", img.size)
    out.paste(img.convert("RGBA"), (0, 0), mask)
    return out


def fit_text(draw, text, fp, size, max_w, min_size=24):
    while size > min_size:
        f = font(fp, size)
        if draw.textlength(text, font=f) <= max_w:
            return f
        size -= 2
    return font(fp, min_size)


def logo_card(logo, max_h, pad):
    lg = contain(logo.convert("RGBA"), 10_000, max_h)
    card = Image.new("RGBA", (lg.width + pad * 2, lg.height + pad * 2), (255, 255, 255, 255))
    card = rounded(card, 18)
    card.alpha_composite(lg, (pad, pad))
    return card


def band(width, logo, name, sub, fp, accent):
    k = max(width / 600, 1.0)  # 600px幅を基準に、幅に合わせて大きくする
    h = round((96 if sub else 80) * k)
    pad = round(16 * k)
    b = Image.new("RGBA", (width, h), (255, 255, 255, 255))
    d = ImageDraw.Draw(b)
    x = pad
    if logo is not None:
        lg = contain(logo.convert("RGBA"), 10_000, h - round(24 * k))
        if lg.height < h - round(24 * k):
            lg = logo.convert("RGBA").resize((round(logo.width * (h - 24 * k) / logo.height), round(h - 24 * k)), Image.LANCZOS)
        b.alpha_composite(lg, (x, (h - lg.height) // 2))
        x += lg.width + pad
    f1 = fit_text(d, name, fp, round(34 * k), width - x - pad)
    if sub:
        d.text((x, round(12 * k)), name, font=f1, fill=(20, 20, 20))
        f2 = fit_text(d, sub, fp, round(26 * k), width - x - pad)
        d.text((x, round(56 * k)), sub, font=f2, fill=accent)
    else:
        d.text((x, (h - f1.size) // 2 - 4), name, font=f1, fill=(20, 20, 20))
    return b


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True, choices=["fit", "eyecatch", "square", "shot"])
    ap.add_argument("--base", required=True, help="背景・図・スクショの画像")
    ap.add_argument("--out", required=True)
    ap.add_argument("--size", default="", help="例 1200x630（fit のとき必須）")
    ap.add_argument("--shot", default="", help="アイキャッチに載せる公式スクショ")
    ap.add_argument("--no-shot", action="store_true")
    ap.add_argument("--logo", default="")
    ap.add_argument("--name", default="", help="正式名称")
    ap.add_argument("--title", default="", help="短い見出し")
    ap.add_argument("--em", default="", help="黄色で強調する短い語")
    ap.add_argument("--sub", default="", help="スクショの帯の小見出し")
    ap.add_argument("--font", default="")
    ap.add_argument("--accent", default="#e60033")
    a = ap.parse_args()

    accent = a.accent
    base = Image.open(a.base)
    logo = Image.open(a.logo) if a.logo else None
    need_text = a.mode != "fit"
    fp = find_font(a.font) if need_text else None

    if a.mode == "fit":
        if "x" not in a.size:
            sys.exit("--size を 1200x630 のように指定してください")
        w, h = (int(v) for v in a.size.lower().split("x"))
        cover(base, w, h).save(a.out)

    elif a.mode == "eyecatch":
        W, H = 1200, 630
        img = cover(base, W, H).convert("RGBA")
        shade = Image.new("RGBA", (W, H))
        sd = ImageDraw.Draw(shade)
        for x in range(W):
            t = x / W
            alpha = int(200 - 170 * t) if not a.no_shot else 140
            sd.line([(x, 0), (x, H)], fill=(0, 0, 0, alpha))
        img.alpha_composite(shade)
        shot_left = W
        if a.shot and not a.no_shot:
            sh = Image.open(a.shot).convert("RGB")
            sw, shh = 500, 514
            # 横幅はすべて見せる。縦が長いときだけ上から切る（左右は切らない）
            sh = sh.resize((sw, max(1, round(sh.height * sw / sh.width))), Image.LANCZOS)
            if sh.height > shh:
                sh = sh.crop((0, 0, sw, shh))
            card = Image.new("RGBA", (sh.width + 12, sh.height + 12), (255, 255, 255, 255))
            card.paste(sh, (6, 6))
            card = rounded(card, 20).rotate(-2, expand=True, resample=Image.BICUBIC)
            shadow = Image.new("RGBA", card.size, (0, 0, 0, 0))
            shadow.paste((0, 0, 0, 140), (0, 0), card.split()[3])
            shadow = shadow.filter(ImageFilter.GaussianBlur(18))
            px, py = W - card.width - 36, (H - card.height) // 2
            img.alpha_composite(shadow, (px + 8, py + 16))
            img.alpha_composite(card, (px, py))
            shot_left = px
        if logo is not None:
            img.alpha_composite(logo_card(logo, 96, 16), (52, 44))
        d = ImageDraw.Draw(img)
        text_w = (shot_left - 52 - 28) if shot_left < W else 1096
        big = a.no_shot or not a.shot
        y = H - 48
        lines = []
        if a.em:
            fe = fit_text(d, a.em, fp, 116 if big else 84, text_w)
            lines.append(("em", a.em, fe))
        if a.title:
            ft = fit_text(d, a.title, fp, 116 if big else 84, text_w)
            lines.insert(0, ("title", a.title, ft))
        if a.name:
            fn = fit_text(d, a.name, fp, 58 if big else 46, text_w)
            lines.insert(0, ("name", a.name, fn))
        for kind, txt, f in reversed(lines):
            y -= f.size + (16 if kind == "em" else 10)
            if kind == "em":
                tw = d.textlength(txt, font=f)
                d.rectangle([52, y - 4, 52 + tw + 24, y + f.size + 14], fill="#ffe600")
                d.text((64, y), txt, font=f, fill=(17, 17, 17))
            else:
                d.text((52, y), txt, font=f, fill=(255, 255, 255))
        img.convert("RGB").save(a.out)

    elif a.mode == "square":
        S = 1080
        if a.name or logo is not None:
            # 帯を上に置き、図は帯の下の残りに収める（図の上部を帯で隠さない）
            b = band(S, logo, a.name, a.sub, fp, accent)
            img = Image.new("RGBA", (S, S), (255, 255, 255, 255))
            img.alpha_composite(b, (0, 0))
            area_h = S - b.height
            fig = base.convert("RGB")
            sc = min(S / fig.width, area_h / fig.height)  # 図を切らずに全部収める
            fig = fig.resize((round(fig.width * sc), round(fig.height * sc)), Image.LANCZOS)
            img.paste(fig, ((S - fig.width) // 2, b.height + (area_h - fig.height) // 2))
        else:
            img = cover(base, S, S).convert("RGBA")
        img.convert("RGB").save(a.out)

    elif a.mode == "shot":
        sh = base.convert("RGB")
        W = 600 if sh.width > 600 else sh.width
        sh = sh.resize((W, round(sh.height * W / sh.width)), Image.LANCZOS)
        b = band(W, logo, a.name, a.sub, fp, accent)
        out = Image.new("RGB", (W, b.height + sh.height + 2), "white")
        out.paste(b.convert("RGB"), (0, 0))
        ImageDraw.Draw(out).line([(0, b.height), (W, b.height)], fill=(220, 220, 220), width=2)
        out.paste(sh, (0, b.height + 2))
        out.save(a.out)

    print(f"saved: {a.out}")


if __name__ == "__main__":
    main()
