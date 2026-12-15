import pymupdf
import pytest

from cninfo_pdf import extract_pdf


def test_full_pdf_keeps_first_and_last_pages(tmp_path):
    path = tmp_path / "full.pdf"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "First page marker")
        doc.new_page()
        doc.new_page().insert_text((72, 72), "Last page marker")
        doc.save(path)

    text = extract_pdf(path)
    assert "<!-- page 1 -->\n\nFirst page marker" in text
    assert "<!-- page 3 -->\n\nLast page marker" in text
    assert "<!-- page 2 -->" not in text

    data = path.read_bytes()
    path.write_bytes(data[:len(data) // 2])
    with pytest.raises(ValueError, match="incomplete"):
        extract_pdf(path)


def test_scan_rejects_partial_text_when_ocr_misses_a_page(tmp_path):
    path = tmp_path / "scan.pdf"
    with pymupdf.open() as original:
        page = original.new_page(width=300, height=120)
        page.insert_text((20, 60), "Scanned announcement", fontsize=24)
        png = page.get_pixmap(dpi=160).tobytes("png")
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "Native announcement")
        page = doc.new_page(width=300, height=120)
        page.insert_image(page.rect, stream=png)
        doc.save(path)

    with pytest.raises(ValueError, match="page 2"):
        extract_pdf(path, ocr=lambda _: " \n")
    text = extract_pdf(path, ocr=lambda image: "Scanned announcement" if image.startswith(b"\x89PNG") else "")
    assert "<!-- page 1 -->\n\nNative announcement" in text
    assert "<!-- page 2 -->\n\nScanned announcement" in text
