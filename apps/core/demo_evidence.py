# A small Cyrillic bitmap alphabet keeps the sample PDF independent of system fonts.
GLYPHS = {
    "Д": ("01110", "01010", "01010", "01010", "01010", "11111", "10001"),
    "Е": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "Ё": ("01010", "00000", "11111", "10000", "11110", "10000", "11111"),
    "М": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "О": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "Т": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "Ч": ("10001", "10001", "10001", "01111", "00001", "00001", "00001"),
}


def sample_pdf():
    caption = "ДЕМО ОТЧЁТ"
    actual_text = (b"\xfe\xff" + caption.encode("utf-16-be")).hex().upper()
    drawing = [f"/Span << /ActualText <{actual_text}> >> BDC"]
    for index, character in enumerate(caption):
        for down, row in enumerate(GLYPHS.get(character, ())):
            for across, dot in enumerate(row):
                if dot == "1":
                    drawing.append(f"{50 + 15 * index + 2 * across} {740 - 2 * down} 2 2 re")
    drawing.extend(("f", "EMC"))
    stream = "\n".join(drawing).encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, payload in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(b"%d 0 obj\n%s\nendobj\n" % (index, payload))
    xref = len(pdf)
    pdf.extend(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        pdf.extend(b"%010d 00000 n \n" % offset)
    pdf.extend(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    return bytes(pdf)
