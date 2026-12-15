"""Extract a PDF text layer in a time-limited subprocess; no OCR or disk cache."""
import io
import json
from pathlib import Path
import subprocess
import sys

MAX_BYTES = 12 * 1024 * 1024
MAX_CHARS = 1_500_000


def decode(raw):
    if len(raw) > MAX_BYTES or not raw.startswith(b'%PDF-') or not raw.rstrip().endswith(b'%%EOF'):
        raise ValueError('not a complete supported PDF')
    try:
        from pypdf import PdfReader, apply_configuration
    except ImportError as exc:
        raise ValueError('install news-and-market-data[pdf] to extract PDF text') from exc
    with apply_configuration(maximum_declared_stream_length=MAX_BYTES, zlib_maximum_output_length=24<<20):
        reader = PdfReader(io.BytesIO(raw), strict=True)
        if reader.is_encrypted or not 1 <= len(reader.pages) <= 100:
            raise ValueError('encrypted PDF or outside 1..100 pages')
        texts, total = [], 0
        for page in reader.pages:
            text = page.extract_text().strip()
            total += len(text)
            if not text or total > MAX_CHARS or '\ufffd' in text:
                raise ValueError('missing/unreadable text layer or extracted text exceeds limit')
            texts.append(text)
        return texts


def pages(raw):
    if len(raw) > MAX_BYTES:
        raise ValueError('PDF exceeds download budget')
    try:
        proc = subprocess.run([sys.executable, '-I', '-B', str(Path(__file__).resolve())], input=raw,
                              capture_output=True, timeout=25)
    except subprocess.TimeoutExpired as exc:
        raise ValueError('PDF text extraction exceeded 25 seconds') from exc
    if proc.returncode:
        message = proc.stdout.decode('utf8', errors='replace')[:240]
        raise ValueError(message or 'PDF text extraction failed')
    return json.loads(proc.stdout)


if __name__ == '__main__':
    try:
        texts = decode(sys.stdin.buffer.read(MAX_BYTES + 1))
        sys.stdout.buffer.write(json.dumps(texts, ensure_ascii=False).encode('utf8'))
    except Exception as exc:
        # Keep an incomplete extraction out of the success channel.
        message = str(exc) if isinstance(exc, ValueError) else f'unsupported PDF ({type(exc).__name__})'
        sys.stdout.buffer.write(message[:240].encode('utf8', errors='replace'))
        sys.exit(1)
