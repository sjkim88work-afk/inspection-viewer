"""도면 원본을 화면용 PNG로 변환한다. 원본은 건드리지 않는다."""
import threading
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageOps

LONG_SIDE = 4000
MAX_PAGES = 30
TYPES = {".pdf", ".png", ".jpg", ".jpeg"}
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


def _image(src, outdir):
    with Image.open(src, formats=("PNG", "JPEG")) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im)
        im = im.convert("RGB")
        im.thumbnail((LONG_SIDE, LONG_SIDE))
        im.save(outdir / "1.png")
    return 1
