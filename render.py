"""도면 원본을 화면용 PNG로 변환한다. 원본은 건드리지 않는다."""
import threading
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageOps, TiffImagePlugin  # noqa: F401  (실행파일에 TIF 지원이 들어가게 한다)

LONG_SIDE = 4000
MAX_PAGES = 30
TYPES = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}
Image.MAX_IMAGE_PIXELS = 150_000_000  # A0를 400dpi로 스캔한 도면(약 2억 5천만 화소)까지 연다. 이 값의 두 배를 넘으면 거부된다
_lock = threading.Lock()  # PDFium은 동시 호출이 안전하지 않다


def render(src: Path, outdir: Path) -> int:
    try:
        return _pdf(src, outdir) if src.suffix == ".pdf" else _image(src, outdir)
    except ValueError:
        raise
    except Exception as e:
        raise ValueError("도면 파일을 열 수 없습니다. 파일이 손상되었거나 암호가 걸려 있는지 확인하세요.") from e


def _pdf(src, outdir):
    with _lock:
        pdf = pdfium.PdfDocument(src)
        try:
            n = len(pdf)
            if not 1 <= n <= MAX_PAGES:
                raise ValueError(f"도면은 1~{MAX_PAGES}쪽까지 등록할 수 있습니다. (현재 {n}쪽)")
            for i in range(n):
                page = pdf[i]
                scale = min(LONG_SIDE / max(page.get_size()), 300 / 72)
                page.render(scale=scale).to_pil().convert("RGB").save(outdir / f"{i + 1}.png")
            return n
        finally:
            pdf.close()


def render_picture(f, out: Path, size, trim=False) -> None:
    """로고나 서명을 투명 배경을 살려 PNG로 저장한다. trim이면 둘레의 빈 여백을 잘라낸다."""
    try:
        with Image.open(f, formats=("PNG", "JPEG")) as im:
            im = ImageOps.exif_transpose(im).convert("RGBA")
            if trim:
                ink = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im).convert("L").point(lambda v: 255 * (v < 200))
                if not ink.getbbox():
                    raise ValueError("빈 그림")
                im = im.crop(ink.getbbox())
            im.thumbnail(size)
            im.save(out)
    except Exception as e:
        raise ValueError("그림을 읽을 수 없습니다. 내용이 있는 PNG나 JPG 파일을 선택하세요.") from e


def _image(src, outdir):
    # 경로로 열면 Pillow가 회전 정보가 있는 압축 안 된 TIF를 깨뜨려 읽으므로 파일 객체로 연다
    with open(src, "rb") as f, Image.open(f, formats=("PNG", "JPEG", "TIFF")) as im:
        n = getattr(im, "n_frames", 1) if im.format == "TIFF" else 1
        if n > MAX_PAGES:
            raise ValueError(f"도면은 1~{MAX_PAGES}쪽까지 등록할 수 있습니다. (현재 {n}쪽)")
        for i in range(n):
            if n > 1:
                im.seek(i)
            im.load()
            # TIF는 여는 과정에서 이미 회전 정보가 적용된다. 다시 적용하면 두 번 돌아간다
            _page(im.copy() if im.format == "TIFF" else ImageOps.exif_transpose(im)).save(outdir / f"{i + 1}.png")
    return n


def _page(im):
    scanned = im.mode == "1"
    if scanned:
        im = im.convert("L")
    elif im.mode.startswith("I;16"):  # 16비트 회색조는 그대로 바꾸면 모두 하얗게 된다
        im = im.convert("I").point(lambda v: v / 257).convert("L")
    elif im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im)
    if im.mode != "L":
        im = im.convert("RGB")
    ratio = max(im.size) / LONG_SIDE
    im.thumbnail((LONG_SIDE, LONG_SIDE))
    if scanned and ratio > 1:  # 흑백 스캔을 줄이면 가는 선이 흐려지므로 줄인 만큼 다시 진하게 한다
        im = im.point([max(0, round(255 - (255 - v) * ratio)) for v in range(256)])
    return im.convert("RGB")
