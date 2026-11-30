"""A small PDF writer for the monthly report: text, boxes, lines, simple shapes and photos.

Written here rather than adding a PDF library, so the Windows build stays as it is. Uses the
two fonts every PDF reader has built in (Helvetica and Helvetica Bold), so nothing is embedded
except the photos (JPEG, stored as they are). Positions are in points (1/72 inch) from the top
left of an A4 page, which makes laying out a report easier than PDF's bottom-left origin.
"""
import zlib

A4_W, A4_H = 595.28, 841.89

_HELV = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556,
    556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778,
    722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278,
    278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584, 761, 556, 0, 222, 556,
    333, 1000, 556, 556, 333, 1000, 667, 333, 1000, 0, 611, 0, 0, 222, 222, 333, 333, 350, 556, 1000,
    333, 1000, 500, 333, 944, 0, 500, 667, 278, 333, 556, 556, 556, 556, 260, 556, 333, 737, 370, 556,
    584, 333, 737, 333, 400, 584, 333, 333, 333, 556, 537, 278, 333, 333, 365, 556, 834, 834, 834, 611,
    667, 667, 667, 667, 667, 667, 1000, 722, 667, 667, 667, 667, 278, 278, 278, 278, 722, 722, 778, 778,
    778, 778, 778, 584, 778, 722, 722, 722, 722, 667, 667, 611, 556, 556, 556, 556, 556, 556, 889, 500,
    556, 556, 556, 556, 278, 278, 278, 278, 556, 556, 556, 556, 556, 556, 556, 584, 611, 556, 556, 556,
    556, 500, 556, 500,
)

_HELV_BOLD = (
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556,
    556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778,
    722, 278, 556, 722, 611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333,
    278, 333, 584, 556, 333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
    611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584, 761, 556, 0, 278, 556,
    500, 1000, 556, 556, 333, 1000, 667, 333, 1000, 0, 611, 0, 0, 278, 278, 500, 500, 350, 556, 1000,
    333, 1000, 556, 333, 944, 0, 500, 667, 278, 333, 556, 556, 556, 556, 280, 556, 333, 737, 370, 556,
    584, 333, 737, 333, 400, 584, 333, 333, 333, 611, 556, 278, 333, 333, 365, 556, 834, 834, 834, 611,
    722, 722, 722, 722, 722, 722, 1000, 722, 667, 667, 667, 667, 278, 278, 278, 278, 722, 722, 778, 778,
    778, 778, 778, 584, 778, 722, 722, 722, 722, 667, 667, 611, 556, 556, 556, 556, 556, 556, 889, 556,
    556, 556, 556, 556, 278, 278, 278, 278, 611, 611, 611, 611, 611, 611, 611, 584, 611, 611, 611, 611,
    611, 556, 611, 556,
)


def _hex(colour):
    """'#1d4ed8' -> (r, g, b) from 0 to 1."""
    c = colour.lstrip("#")
    return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _num(v):
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


def encode(text):
    """Text as the built-in fonts' bytes (Windows-1252); anything else becomes '?'."""
    text = str(text).replace("−", "-").replace(" ", " ").replace(" ", " ")
    return text.encode("cp1252", "replace")


def width(text, size, bold=False):
    table = _HELV_BOLD if bold else _HELV
    return sum(table[b - 32] if b >= 32 else 0 for b in encode(text)) * size / 1000


def wrap(text, max_width, size, bold=False):
    """Splits text into lines no wider than max_width."""
    lines = []
    for para in str(text).split("\n"):
        line = ""
        for word in para.split(" "):
            trial = (line + " " + word) if line else word
            if width(trial, size, bold) <= max_width or not line:
                line = trial
            else:
                lines.append(line)
                line = word
            while width(line, size, bold) > max_width and len(line) > 1:   # one very long word
                cut = len(line)
                while cut > 1 and width(line[:cut], size, bold) > max_width:
                    cut -= 1
                lines.append(line[:cut])
                line = line[cut:]
        lines.append(line)
    return lines


def fit(text, max_width, size, bold=False):
    """Text shortened with '...' to fit max_width."""
    text = str(text)
    if width(text, size, bold) <= max_width:
        return text
    while text and width(text + "...", size, bold) > max_width:
        text = text[:-1]
    return text.rstrip() + "..."


class Pdf:
    def __init__(self, title="", author=""):
        self.title, self.author = title, author
        self.pages = []           # list of lists of content operators
        self.images = []          # (jpeg bytes, width px, height px, grey)
        self.page_images = []     # per page: image numbers used
        self.new_page()

    @property
    def ops(self):
        return self.pages[self.current]

    def new_page(self):
        self.pages.append([])
        self.page_images.append(set())
        self.current = len(self.pages) - 1

    def goto(self, index):
        """Draw on an earlier page (for footers once the number of pages is known)."""
        self.current = index

    # ---- drawing (y measured down from the top of the page) ----

    def _y(self, y):
        return A4_H - y

    def _fill(self, colour):
        r, g, b = _hex(colour)
        return f"{_num(r)} {_num(g)} {_num(b)} rg"

    def _stroke(self, colour):
        r, g, b = _hex(colour)
        return f"{_num(r)} {_num(g)} {_num(b)} RG"

    def rect(self, x, y, w, h, fill=None, stroke=None, line=0.75, radius=0):
        if not fill and not stroke:
            return
        ops = ["q"]
        if fill:
            ops.append(self._fill(fill))
        if stroke:
            ops += [self._stroke(stroke), f"{_num(line)} w"]
        if radius:
            ops.append(self._round_path(x, y, w, h, min(radius, w / 2, h / 2)))
        else:
            ops.append(f"{_num(x)} {_num(self._y(y + h))} {_num(w)} {_num(h)} re")
        ops.append("B" if fill and stroke else ("f" if fill else "S"))
        ops.append("Q")
        self.ops.append(" ".join(ops))

    def _round_path(self, x, y, w, h, r):
        k = 0.5523 * r
        x0, x1, top, bot = x, x + w, self._y(y), self._y(y + h)
        n = _num
        return " ".join([
            f"{n(x0 + r)} {n(top)} m", f"{n(x1 - r)} {n(top)} l",
            f"{n(x1 - r + k)} {n(top)} {n(x1)} {n(top - r + k)} {n(x1)} {n(top - r)} c",
            f"{n(x1)} {n(bot + r)} l",
            f"{n(x1)} {n(bot + r - k)} {n(x1 - r + k)} {n(bot)} {n(x1 - r)} {n(bot)} c",
            f"{n(x0 + r)} {n(bot)} l",
            f"{n(x0 + r - k)} {n(bot)} {n(x0)} {n(bot + r - k)} {n(x0)} {n(bot + r)} c",
            f"{n(x0)} {n(top - r)} l",
            f"{n(x0)} {n(top - r + k)} {n(x0 + r - k)} {n(top)} {n(x0 + r)} {n(top)} c", "h"])

    def line(self, x1, y1, x2, y2, colour="#000000", line=0.75, cap=0):
        self.ops.append(f"q {self._stroke(colour)} {_num(line)} w {cap} J {_num(x1)} {_num(self._y(y1))} m "
                        f"{_num(x2)} {_num(self._y(y2))} l S Q")

    def polyline(self, points, colour="#000000", line=1, cap=1, join=1):
        if len(points) < 2:
            return
        path = " ".join(f"{_num(x)} {_num(self._y(y))} {'m' if i == 0 else 'l'}" for i, (x, y) in enumerate(points))
        self.ops.append(f"q {self._stroke(colour)} {_num(line)} w {cap} J {join} j {path} S Q")

    def circle(self, cx, cy, r, fill=None, stroke=None, line=1):
        k = 0.5523 * r
        y = self._y(cy)
        n = _num
        path = " ".join([
            f"{n(cx + r)} {n(y)} m",
            f"{n(cx + r)} {n(y + k)} {n(cx + k)} {n(y + r)} {n(cx)} {n(y + r)} c",
            f"{n(cx - k)} {n(y + r)} {n(cx - r)} {n(y + k)} {n(cx - r)} {n(y)} c",
            f"{n(cx - r)} {n(y - k)} {n(cx - k)} {n(y - r)} {n(cx)} {n(y - r)} c",
            f"{n(cx + k)} {n(y - r)} {n(cx + r)} {n(y - k)} {n(cx + r)} {n(y)} c", "h"])
        ops = ["q"]
        if fill:
            ops.append(self._fill(fill))
        if stroke:
            ops += [self._stroke(stroke), f"{_num(line)} w"]
        ops += [path, "B" if fill and stroke else ("f" if fill else "S"), "Q"]
        self.ops.append(" ".join(ops))

    def path(self, ops_text, fill=None, stroke=None, line=1, origin=(0, 0), scale=1.0):
        """Raw path operators in a box whose top left is origin, y down, scaled (for the logo)."""
        ox, oy = origin
        cm = f"{_num(scale)} 0 0 {_num(-scale)} {_num(ox)} {_num(self._y(oy))} cm"
        ops = ["q", cm]
        if fill:
            ops.append(self._fill(fill))
        if stroke:
            ops += [self._stroke(stroke), f"{_num(line)} w 1 J 1 j"]
        ops += [ops_text, "B" if fill and stroke else ("f" if fill else "S"), "Q"]
        self.ops.append(" ".join(ops))

    def text(self, x, y, s, size=10, bold=False, colour="#000000", align="left"):
        """One line of text; y is the baseline."""
        if s is None or s == "":
            return
        if align != "left":
            w = width(s, size, bold)
            x -= w if align == "right" else w / 2
        raw = encode(s).replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
        body = raw.decode("latin-1")
        self.ops.append(f"BT /{'F2' if bold else 'F1'} {_num(size)} Tf {self._fill(colour)} "
                        f"{_num(x)} {_num(self._y(y))} Td ({body}) Tj ET")

    def paragraph(self, x, y, s, max_width, size=10, bold=False, colour="#000000", leading=None):
        """Wrapped text from baseline y. Returns the y below the last line."""
        leading = leading or size * 1.35
        for ln in wrap(s, max_width, size, bold):
            self.text(x, y, ln, size, bold, colour)
            y += leading
        return y

    def image(self, jpeg, px_w, px_h, x, y, w, h, grey=False):
        """A JPEG photo drawn into the box (x, y, w, h)."""
        if not jpeg:
            return
        self.images.append((jpeg, int(px_w), int(px_h), grey))
        n = len(self.images)
        self.page_images[self.current].add(n)
        self.ops.append(f"q {_num(w)} 0 0 {_num(h)} {_num(x)} {_num(self._y(y + h))} cm /Im{n} Do Q")

    # ---- writing ----

    def output(self):
        objs = {}
        n_pages = len(self.pages)
        # 1 catalog, 2 pages, 3 font, 4 bold font, 5 info, then images, then page + content pairs.
        first_img = 6
        first_page = first_img + len(self.images)
        page_ids = [first_page + 2 * i for i in range(n_pages)]
        objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
        objs[2] = ("<< /Type /Pages /Kids [" + " ".join(f"{p} 0 R" for p in page_ids) +
                   f"] /Count {n_pages} >>").encode()
        objs[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
        objs[4] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"

        def pdf_str(s):
            return b"(" + encode(s).replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"
        objs[5] = (b"<< /Title " + pdf_str(self.title) + b" /Author " + pdf_str(self.author) +
                   b" /Producer (A.S.D Home Security) >>")
        streams = {}
        for i, (jpeg, w, h, grey) in enumerate(self.images):
            objs[first_img + i] = (f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} "
                                   f"/ColorSpace /{'DeviceGray' if grey else 'DeviceRGB'} /BitsPerComponent 8 "
                                   f"/Filter /DCTDecode /Length {len(jpeg)} >>").encode()
            streams[first_img + i] = jpeg
        for i, ops in enumerate(self.pages):
            pid = page_ids[i]
            xo = " ".join(f"/Im{n} {first_img + n - 1} 0 R" for n in sorted(self.page_images[i]))
            res = "<< /Font << /F1 3 0 R /F2 4 0 R >>" + (f" /XObject << {xo} >>" if xo else "") + " >>"
            objs[pid] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_num(A4_W)} {_num(A4_H)}] "
                         f"/Resources {res} /Contents {pid + 1} 0 R >>").encode()
            data = zlib.compress("\n".join(ops).encode("latin-1"), 6)
            objs[pid + 1] = f"<< /Length {len(data)} /Filter /FlateDecode >>".encode()
            streams[pid + 1] = data
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = {}
        for num in sorted(objs):
            offsets[num] = len(out)
            out += f"{num} 0 obj\n".encode() + objs[num]
            if num in streams:
                out += b"\nstream\n" + streams[num] + b"\nendstream"
            out += b"\nendobj\n"
        xref = len(out)
        top = max(objs) + 1
        out += f"xref\n0 {top}\n0000000000 65535 f \n".encode()
        for num in range(1, top):
            out += f"{offsets[num]:010d} 00000 n \n".encode()
        out += f"trailer\n<< /Size {top} /Root 1 0 R /Info 5 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
        return bytes(out)
