"""Extract one already-downloaded CNINFO PDF without writing to staging."""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

import pymupdf

MAX_PDF_BYTES = 64 * 1024 * 1024
MAX_PDF_PAGES = 500
MAX_RASTER_EDGE = 4096
OCR_TIMEOUT_MS = 120_000


def extract_pdf(path: Path, *, ocr: Callable[[bytes], str] | None = None,
                max_pages: int = MAX_PDF_PAGES, sort: bool = True) -> str:
    """Return page-marked Markdown or reject the document; never emit partial text."""
    with path.open("rb") as file:
        data = file.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES:
        raise ValueError("PDF exceeds 64 MiB")
    if not data.startswith(b"%PDF-") or not data[-4096:].rstrip().endswith(b"%%EOF"):
        raise ValueError("not a complete PDF (invalid header or incomplete end marker)")

    parts = []
    scraper = None
    with pymupdf.open(stream=data, filetype="pdf") as doc, ExitStack() as stack:
        if doc.is_repaired or doc.needs_pass or not 0 < len(doc) <= min(max_pages, MAX_PDF_PAGES):
            raise ValueError("PDF was repaired, is encrypted, or has an unsupported page count")
        for number, page in enumerate(doc, 1):
            text = page.get_text(sort=sort).strip()
            if not text:
                scale = min(160 / 72, MAX_RASTER_EDGE / max(page.rect.width, page.rect.height, 1))
                pixels = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                if pixels.is_unicolor:
                    continue
                try:
                    image = pixels.tobytes("png")
                    if ocr is not None:
                        text = ocr(image).strip()
                    else:
                        if scraper is None:
                            from pagesift import Scraper

                            scraper = stack.enter_context(Scraper(ocr=True, gpu="off"))
                        result = scraper.parse(image, "page.png", content_type="image/png",
                                               timeout=OCR_TIMEOUT_MS)
                        text = (result.markdown or "").strip()
                except Exception as exc:
                    raise ValueError(f"OCR failed on page {number}: {exc}") from exc
                if not text:
                    raise ValueError(f"OCR found no text on nonblank page {number}")
            parts.append(f"<!-- page {number} -->\n\n{text}")
    if not parts:
        raise ValueError("PDF contains no text")
    return "\n\n".join(parts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    args = parser.parse_args()
    try:
        text = extract_pdf(args.pdf)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"{args.pdf}: {exc}\n")
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
