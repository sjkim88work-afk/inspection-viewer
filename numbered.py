"""원본 도면 이미지 위에 번호를 그려 넘버링 도면 PDF를 만든다. 원본은 읽기만 한다."""
import io

from PIL import Image, ImageDraw, ImageFont

RED = (200, 16, 46)
KOREAN = ("malgunbd.ttf", "malgun.ttf", "/System/Library/Fonts/AppleSDGothicNeo.ttc", "NanumGothicBold.ttf")


def _font(size):
    for name in KOREAN:
        try:
            return ImageFont.truetype(name, size), True
        except OSError:
            pass
    return ImageFont.load_default(size), False


def _fit(items, font, width):
    """한 줄에 들어가는 만큼만 적고 나머지는 '외 N건'으로 줄인다."""
    for n in range(len(items), 0, -1):
        text = "   ".join(items[:n]) + (f"   외 {len(items) - n}건" if n < len(items) else "")
        if font.getlength(text) <= width:
            return text
    return f"적용 품번 {len(items)}건" if items else "적용 품번 없음"


def make_pdf(pages, balloons, stamp, items, title, logo=None) -> bytes:
    """pages: PNG 경로 목록, balloons: [{no,page,x,y}], stamp·items: 각 쪽 아래에 찍을 문서 정보와 적용 품번"""
    out = []
    for i, path in enumerate(pages, 1):
        with Image.open(path) as src:
            im = src.convert("RGB")
        long = max(im.size)
        r, line = long * .0105, max(2, round(long * .0014))
        num, _ = _font(round(r * 1.25))
        d = ImageDraw.Draw(im)
        for b in balloons:
            if b["page"] != i:
                continue
            x, y, text = b["x"] * im.width, b["y"] * im.height, str(b["no"])
            half = max(r, d.textlength(text, font=num) / 2 + r * .45)
            d.rounded_rectangle((x - half, y - r, x + half, y + r), radius=r, fill="white", outline=RED, width=line)
            d.text((x, y), text, fill=RED, font=num, anchor="mm")
        # 도면을 가리지 않도록 아래에 여백을 붙여 문서 정보를 찍는다
        font, korean = _font(round(long * .011))
        row = round(long * .02)
        mark = None
        if logo:
            with Image.open(logo) as src:
                mark = src.convert("RGBA")
            mark.thumbnail((im.width // 4, row * 2))
        lines = [_fit(items, font, im.width - row * 2 - (mark.width if mark else 0)), f"{stamp}   {i}/{len(pages)}"]
        page = Image.new("RGB", (im.width, im.height + row * 5 // 2), "white")
        page.paste(im)
        pen = ImageDraw.Draw(page)
        for k, text in enumerate(lines):
            if not korean:
                text = text.encode("ascii", "replace").decode()
            pen.text((row / 2, im.height + row * (k + .75)), text, fill=RED, font=font, anchor="lm")
        if mark:
            page.paste(mark, (im.width - mark.width - row // 2, im.height + (row * 5 // 2 - mark.height) // 2), mark)
        out.append(page)
    buf = io.BytesIO()
    # 긴 변을 A3(420mm)에 맞춘다
    out[0].save(buf, "PDF", save_all=True, append_images=out[1:], resolution=max(out[0].size) / (420 / 25.4), title=title, quality=92)
    return buf.getvalue()
