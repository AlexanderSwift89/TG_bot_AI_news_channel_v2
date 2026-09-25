"""Render the Open Graph raster of the business landing.

Source artwork is `scripts/favicon-source.png` (256×256 brand mark), the same
mark the favicons are cut from. The card is 1200×630 -- the size link previews
ask for -- on the site's paper `#f4f1ea` with a band in the primary `#1257d5`,
the mark, the wordmark and the Russian subtitle. Deploy copies the committed
raster from `app/static/`; it does not rerun this script.

Fonts are looked up in order (Segoe UI, Arial, DejaVu Sans, then Pillow's
built-in) so the script runs on a Windows workstation and in a Linux CI alike;
the text metrics differ a little between them, the layout does not.

- `og-business.png` — 1200×630 opaque PNG (`og:image`, `twitter:image`)
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "app" / "static"
SOURCE_PNG = ROOT / "scripts" / "favicon-source.png"
OUTPUT_PNG = STATIC_DIR / "og-business.png"

WIDTH, HEIGHT = 1200, 630
PAPER = (244, 241, 234)
PRIMARY = (18, 87, 213)
ON_PRIMARY = (255, 255, 255)
INK = (23, 32, 31)
INK_SOFT = (79, 92, 88)

WORDMARK = "AI News Desk"
SUBTITLE = "Отраслевой новостной канал под ключ"
TAGLINE = "Каждый рабочий день · ни один текст без вашего «Одобрить»"
URL = "ainewsdesk.ru/business/"

FONT_CANDIDATES = (
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)
BOLD_CANDIDATES = (
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


def load_font(size: int, candidates: tuple[str, ...]) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in candidates:
        path = Path(candidate)
        if path.exists():
            return ImageFont.truetype(str(path), size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1: the bitmap default has one size
        return ImageFont.load_default()


def render(output: Path = OUTPUT_PNG, source: Path = SOURCE_PNG) -> None:
    card = Image.new("RGB", (WIDTH, HEIGHT), PAPER)
    draw = ImageDraw.Draw(card)

    # The primary band along the foot of the card carries the address.
    band_top = HEIGHT - 96
    draw.rectangle((0, band_top, WIDTH, HEIGHT), fill=PRIMARY)
    url_font = load_font(30, BOLD_CANDIDATES + FONT_CANDIDATES)
    draw.text((80, band_top + 30), URL, font=url_font, fill=ON_PRIMARY)

    # The brand mark, scaled from the favicon source, composited over the paper.
    mark = Image.open(source).convert("RGBA")
    mark_size = 200
    mark = mark.resize((mark_size, mark_size), Image.LANCZOS)
    mark_x, mark_y = 80, 96
    card.paste(mark, (mark_x, mark_y), mark)

    # The wordmark beside the mark, the subtitle and tagline beneath.
    text_x = mark_x + mark_size + 48
    wordmark_font = load_font(84, BOLD_CANDIDATES + FONT_CANDIDATES)
    draw.text((text_x, mark_y + 26), WORDMARK, font=wordmark_font, fill=INK)
    subtitle_font = load_font(40, FONT_CANDIDATES)
    draw.text((text_x, mark_y + 138), SUBTITLE, font=subtitle_font, fill=INK_SOFT)

    tagline_font = load_font(30, FONT_CANDIDATES)
    draw.text((mark_x, mark_y + mark_size + 96), TAGLINE, font=tagline_font, fill=INK)

    # A thin rule in the primary between the mark and the band.
    draw.rectangle((mark_x, mark_y + mark_size + 56, mark_x + 160, mark_y + mark_size + 62), fill=PRIMARY)

    output.parent.mkdir(parents=True, exist_ok=True)
    card.save(output, format="PNG", optimize=True)


def main() -> None:
    render()
    print(f"{OUTPUT_PNG.relative_to(ROOT)}: {OUTPUT_PNG.stat().st_size} bytes")


if __name__ == "__main__":
    main()
