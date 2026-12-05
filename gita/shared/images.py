import io
from typing import Any

from gita.config import (
    KPRO_REPORT_CAPTURE_AUTO_CROP_ENABLED,
    KPRO_REPORT_CAPTURE_CROP_MARGIN_PX,
    KPRO_REPORT_CAPTURE_CROP_WHITE_THRESHOLD,
)


try:
    from PIL import Image
except Exception:
    Image = None


def render_pdf_first_page_to_image(pdf_bytes: bytes, *, zoom: float = 2.0) -> Any:
    try:
        import fitz
    except Exception as exc:
        raise RuntimeError("PyMuPDF belum terinstall untuk render PDF export Google Sheets.") from exc
    if Image is None:
        raise RuntimeError("Pillow belum tersedia, tidak bisa render PDF.")

    document = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        page = document.load_page(0)
        pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        return Image.open(io.BytesIO(pixmap.tobytes("png"))).convert("RGB")
    finally:
        document.close()


def resize_image_to_width(image: Any, width: int) -> Any:
    if image.width == width:
        return image
    height = max(1, int(image.height * (width / image.width)))
    resampling = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS
    return image.resize((width, height), resampling)


def crop_image_to_visible_content(image: Any, *, margin_px: int | None = None) -> Any:
    if not KPRO_REPORT_CAPTURE_AUTO_CROP_ENABLED or Image is None:
        return image
    if image.mode != "RGB":
        image = image.convert("RGB")

    threshold = KPRO_REPORT_CAPTURE_CROP_WHITE_THRESHOLD
    margin = KPRO_REPORT_CAPTURE_CROP_MARGIN_PX if margin_px is None else max(0, margin_px)
    width, height = image.size
    pixels = image.load()
    left = width
    top = height
    right = -1
    bottom = -1

    for y in range(height):
        for x in range(width):
            r, g, b = pixels[x, y]
            if r < threshold or g < threshold or b < threshold:
                if x < left:
                    left = x
                if y < top:
                    top = y
                if x > right:
                    right = x
                if y > bottom:
                    bottom = y

    if right < left or bottom < top:
        return image

    left = max(0, left - margin)
    top = max(0, top - margin)
    right = min(width, right + margin + 1)
    bottom = min(height, bottom + margin + 1)

    if left == 0 and top == 0 and right == width and bottom == height:
        return image
    return image.crop((left, top, right, bottom))
