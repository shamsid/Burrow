"""Small test documents made on the fly, so the repository holds no binary files."""

from __future__ import annotations

from pathlib import Path

LEASE_MD = """# Lease agreement

The landlord is Oak Lane Homes. The tenant is Sara Malik.

## 1. Rent

The monthly rent is 1,200 dollars. It is due on the first day of each month.
Late payment adds a fee of 50 dollars.

## 2. Termination

### 2.1 Notice period

Either party may end this lease with sixty days written notice.
Notice must be sent by post.

| Item | Amount |
| --- | --- |
| Deposit | 2,400 |
| Key fee | 40 |

- The deposit is returned within thirty days.
- Keys are returned on the last day.
"""


def text_pdf(path: Path, pages: list[list[str]]) -> Path:
    """A PDF with a real text layer: one Helvetica line per string."""
    objects: list[bytes] = []
    kids = []
    font_id = 3
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(b"")  # pages, filled in below
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for lines in pages:
        ops = ["BT", "/F1 12 Tf", "72 720 Td", "16 TL"]
        for line in lines:
            safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"({safe}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1")
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        content_id = len(objects)
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R"
            b" /Resources << /Font << /F1 %d 0 R >> >> >>" % (content_id, font_id)
        )
        kids.append(len(objects))
    objects[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
        b" ".join(b"%d 0 R" % k for k in kids),
        len(kids),
    )
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    path.write_bytes(bytes(out))
    return path


def scanned_pdf(path: Path, lines: list[str]) -> Path:
    """A PDF that is only a picture of text, like a scanned letter."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1275, 1650), "white")
    draw = ImageDraw.Draw(image)
    font = None
    for candidate in (
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/Library/Fonts/Arial.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ):
        if Path(candidate).exists():
            font = ImageFont.truetype(candidate, 30)
            break
    font = font or ImageFont.load_default(size=30)
    y = 150
    for line in lines:
        draw.text((110, y), line, fill="black", font=font)
        y += 52 if line else 30
    image.save(path, resolution=150)
    return path


def word_doc(path: Path) -> Path:
    from docx import Document

    doc = Document()
    doc.add_heading("Service contract", 0)
    doc.add_heading("Payment", 1)
    doc.add_paragraph("Invoices are paid within fourteen days. The hourly rate is 95 dollars.")
    doc.add_heading("Confidentiality", 1)
    doc.add_paragraph("Both parties keep client names private for five years.")
    table = doc.add_table(rows=3, cols=2)
    for i, (a, b) in enumerate([("Role", "Rate"), ("Partner", "180"), ("Associate", "95")]):
        table.cell(i, 0).text = a
        table.cell(i, 1).text = b
    doc.save(path)
    return path
