"""One-page PDF reader. Stored originals stay untouched; rendering is on demand."""
import base64
import ctypes
import math
from io import BytesIO
from threading import Lock
from urllib.parse import urlsplit

from flask import abort, render_template, request
import pypdfium2 as pdfium
import pypdfium2.raw as raw

# PDFium is not thread safe. Never render concurrent pages in a worker.
_lock = Lock()


def _links(doc, page):
    result = []
    start = ctypes.c_int()
    link = raw.FPDF_LINK()
    for _ in range(100):
        if not raw.FPDFLink_Enumerate(page.raw, ctypes.byref(start), ctypes.byref(link)):
            break
        action = raw.FPDFLink_GetAction(link)
        if not action or raw.FPDFAction_GetType(action) != raw.PDFACTION_URI:
            continue
        length = raw.FPDFAction_GetURIPath(doc.raw, action, None, 0)
        if not 1 < length <= 2049:
            continue
        buf = ctypes.create_string_buffer(length)
        raw.FPDFAction_GetURIPath(doc.raw, action, buf, length)
        try:
            url = buf.value.decode("utf-8")
            parsed = urlsplit(url)
            if (parsed.scheme in ("http", "https") and parsed.hostname and
                    not parsed.username and not parsed.password and
                    not any(ord(c) < 32 for c in url) and url not in result):
                result.append(url)
        except (UnicodeError, ValueError):
            continue
        if len(result) >= 30:
            break
    return result


def read_pdf_page(data, number):
    """Render one bounded page; no disk, external services or persistent copies."""
    if not data or len(data) > 5 * 1024 * 1024:
        raise ValueError("Unsupported PDF size")
    with _lock:
        doc = pdfium.PdfDocument(data)
        try:
            count = len(doc)
            if not 1 <= number <= count:
                raise IndexError("Page outside document")
            page = doc[number - 1]
            try:
                width, height = page.get_size()
                if not all(math.isfinite(v) and 1 <= v <= 20000 for v in (width, height)):
                    raise ValueError("Unsupported page size")
                scale = min(2, 1500 / max(width, height))
                bitmap = page.render(scale=scale)
                try:
                    image = bitmap.to_pil()
                    try:
                        output = BytesIO()
                        rgb = image.convert("RGB")
                        try:
                            rgb.save(output, format="JPEG", quality=88, optimize=True)
                        finally:
                            rgb.close()
                        encoded = base64.b64encode(output.getvalue()).decode("ascii")
                    finally:
                        image.close()
                finally:
                    bitmap.close()
                textpage = page.get_textpage()
                try:
                    text = textpage.get_text_range(0, min(textpage.count_chars(), 16000))
                finally:
                    textpage.close()
                return dict(count=count, image=encoded, text=text, links=_links(doc, page))
            finally:
                page.close()
        finally:
            doc.close()


def reader_response(title, data, back, download, inline, reader):
    raw_page = request.args.get("page", "1")
    if not raw_page.isascii() or not raw_page.isdigit() or len(raw_page) > 7 or int(raw_page) < 1:
        abort(400, description="Choose a valid page number.")
    number = int(raw_page)
    try:
        content = read_pdf_page(data, number)
    except IndexError:
        abort(404, description="That PDF page does not exist.")
    except (pdfium.PdfiumError, ValueError, OSError, RuntimeError):
        # Corrupt/password-protected legacy files may still be downloadable.
        return render_template("pdf_reader.html", title=title, back=back, download=download,
                               inline=inline, reader=reader, number=number, content=None), 422
    return render_template("pdf_reader.html", title=title, back=back, download=download,
                           inline=inline, reader=reader, number=number, content=content)
