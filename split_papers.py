#!/usr/bin/env python3
"""
split_papers.py - cut AQA Further Maths past papers into one image per question.

For each topic (Mechanics, Discrete) and year it:
  1. downloads the question paper (QP) and mark scheme (MS) PDFs (cached in ./pdfs),
  2. finds where each numbered question starts,
  3. crops every question (and its mark scheme rows) into a PNG,
  4. writes questions.json and question images beside index.html.

Install once:   pip install pdfplumber pypdfium2 pillow numpy
Run:            python split_papers.py --debug     (first run: check the debug/ images)
                python split_papers.py             (normal run)

You can also drop PDFs into ./pdfs yourself, named like  Mechanics_2019_QP.pdf
and Mechanics_2019_MS.pdf, and the script will use them instead of downloading.
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

try:
    import numpy as np
    import pdfplumber
    from PIL import Image, ImageDraw
except ImportError:
    sys.exit("Missing packages. Run:  pip install pdfplumber pypdfium2 pillow numpy")

BASE_URL = "https://papers.shumph.uk/papers/Further%20Maths/3%20-%20{topic}/June%20{year}%20{kind}.pdf"
TOPICS = {"mechanics": "Mechanics", "discrete": "Discrete"}

QNUM = re.compile(r"^([1-9]\d?)(?:\s*\([a-z]{1,4}\))?$")  # "3", "3(a)"
MARKS_RE = re.compile(r"\[\s*(\d+)\s*marks?\s*\]", re.I)
QP_STOP_MARKERS = ["end of questions", "no questions printed", "additional page", "copyright"]


# --------------------------------------------------------------------------- download
def pdf_url(topic_name: str, year: int, kind: str) -> str:
    return BASE_URL.format(topic=topic_name, year=year, kind=kind)


def fetch(topic_name: str, year: int, kind: str, cache: Path) -> Path | None:
    path = cache / f"{topic_name}_{year}_{kind}.pdf"
    if path.exists() and path.stat().st_size > 1000:
        return path
    url = pdf_url(topic_name, year, kind)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (daily-fm-questions)"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"  ! could not download {url}\n    {e}")
        return None
    if not data.startswith(b"%PDF"):
        print(f"  ! {url} did not return a PDF")
        return None
    cache.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# --------------------------------------------------------------------------- page analysis
def lines_of(page):
    """Text lines with their top/bottom (points, from the top of the page)."""
    return page.extract_text_lines(return_chars=False)


def ms_header_bottom(page) -> float | None:
    """The mark scheme table header ('Q  Marking Guidance  AO  Marks ...'). Returns its bottom edge."""
    H = page.height
    words = [w for w in page.extract_words() if w["top"] < H * 0.3]
    guid = [w for w in words if w["text"].lower() == "guidance"]
    ao = [w for w in words if w["text"] == "AO"]
    for g in guid:
        for a in ao:
            if abs(g["top"] - a["top"]) < 8:
                band = [w for w in words if abs(w["top"] - g["top"]) < 14]
                return max(w["bottom"] for w in band)
    return None


def content_box(page, kind: str, a) -> tuple[float, float]:
    """Vertical range (points) of a page that holds question content, excluding headers and footers."""
    H = page.height
    if kind == "QP":
        top, bottom = H * a.qp_top, H * a.qp_bottom
        for w in page.extract_words():
            if w["text"].lower() == "turn" and w["top"] > H * 0.8:
                bottom = min(bottom, w["top"] - 4)
    else:
        top, bottom = H * a.ms_top, H * a.ms_bottom
        hb = ms_header_bottom(page)
        if hb is not None:
            top = max(top, hb + 8)
    return top, bottom


def find_starts(pdf, kind: str, a) -> list[tuple[int, float]]:
    """Return [(page_index, y_top)] for questions 1, 2, 3, ... in order."""
    margin = a.qp_margin if kind == "QP" else a.ms_margin
    top_f, bot_f = (a.qp_top, a.qp_bottom) if kind == "QP" else (a.ms_top, a.ms_bottom)
    if kind == "QP":
        first = a.qp_first_page
    else:
        first = next((i for i, p in enumerate(pdf.pages) if ms_header_bottom(p) is not None), 0)
    expected, starts = 1, []
    for pi in range(first, len(pdf.pages)):
        page = pdf.pages[pi]
        W, H = page.width, page.height
        cands = []
        for w in page.extract_words():
            if w["x0"] > margin * W or w["top"] < top_f * H or w["bottom"] > bot_f * H:
                continue
            m = QNUM.match(w["text"].strip())
            if m:
                cands.append((w["top"], int(m.group(1))))
        for y, n in sorted(cands):
            if n == expected:  # only accept numbers in sequence: ignores stray digits
                starts.append((pi, y))
                expected += 1
    return starts


def last_question_end(pdf, pi: int, y: float, kind: str) -> tuple[int, float]:
    n = len(pdf.pages)
    if kind == "QP":
        for pj in range(pi, n):
            page = pdf.pages[pj]
            hits = []
            for ln in lines_of(page):
                low = ln["text"].lower()
                if any(m in low for m in QP_STOP_MARKERS) and (pj > pi or ln["top"] > y + 20):
                    hits.append(ln["top"])
            if hits:
                return pj, min(hits) - 6
        return n - 1, pdf.pages[n - 1].height
    pj = pi
    while pj + 1 < n and ms_header_bottom(pdf.pages[pj + 1]) is not None:
        pj += 1  # table continues while the header row is repeated
    return pj, pdf.pages[pj].height


def build_crops(pdf, starts, kind: str, a):
    """For each question: list of (page_index, (x0, top, x1, bottom))."""
    pad = a.pad_qp if kind == "QP" else a.pad_ms
    out = []
    for i, (pi, y) in enumerate(starts):
        ya = max(0.0, y - pad)
        if i + 1 < len(starts):
            pj, yj = starts[i + 1]
            yb = max(0.0, yj - pad)
        else:
            pj, yb = last_question_end(pdf, pi, y, kind)
        crops = []
        for p in range(pi, pj + 1):
            page = pdf.pages[p]
            top, bottom = content_box(page, kind, a)
            t = max(top, ya) if p == pi else top
            b = min(bottom, yb) if p == pj else bottom
            if b - t > 10:
                crops.append((p, (0, t, page.width, b)))
        out.append(crops)
    return out


# --------------------------------------------------------------------------- rendering
def render_question(pdf, crops, a):
    arrays = []
    for p, bbox in crops:
        im = pdf.pages[p].crop(bbox).to_image(resolution=int(72 * a.zoom)).original.convert("L")
        arrays.append(np.asarray(im))
    width = max(x.shape[1] for x in arrays)
    arrays = [
        x if x.shape[1] == width else np.pad(x, ((0, 0), (0, width - x.shape[1])), constant_values=255)
        for x in arrays
    ]
    return tidy(np.vstack(arrays), a)


def tidy(arr, a):
    """Trim trailing white space and shorten very long blank answer areas."""
    h, w = arr.shape
    z = a.zoom
    lo, hi = int(w * 0.14), int(w * 0.93)  # ignore margins when looking for blank rows
    ink = (arr[:, lo:hi] < 170).any(axis=1)
    rows = np.flatnonzero(ink)
    if rows.size == 0:
        return arr
    bottom = min(h, int(rows[-1]) + int(12 * z))
    pieces, cur = [], 0
    if a.collapse_over > 0:
        over, gap = int(a.collapse_over * z), int(a.keep_gap * z)
        blank = np.concatenate(([False], ~ink[:bottom], [False])).astype(np.int8)
        d = np.diff(blank)
        for s, e in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
            if e - s > over:
                pieces.append(arr[cur : s + gap])
                cur = e
    pieces.append(arr[cur:bottom])
    out = np.vstack(pieces)
    return np.vstack([out, np.full((int(8 * z), w), 255, dtype=np.uint8)])


def marks_in(pdf, crops):
    total = 0
    for p, bbox in crops:
        text = pdf.pages[p].crop(bbox).extract_text() or ""
        total += sum(int(m) for m in MARKS_RE.findall(text))
    return total or None


def cut_all(pdf, starts, kind: str, a, out_dir: Path, rel_dir: str, year: int):
    out_dir.mkdir(parents=True, exist_ok=True)
    results = {}
    for n, crops in enumerate(build_crops(pdf, starts, kind, a), start=1):
        if not crops:
            continue
        img = render_question(pdf, crops, a)
        name = f"{year}_q{n:02d}.png"
        Image.fromarray(img).save(out_dir / name, optimize=True)
        results[n] = {
            "src": f"{rel_dir}/{name}",
            "size": [int(img.shape[1]), int(img.shape[0])],
            "marks": marks_in(pdf, crops) if kind == "QP" else None,
        }
    return results


def dump_debug(pdf, starts, kind: str, a, tag: str):
    d = Path(a.debug_dir)
    d.mkdir(parents=True, exist_ok=True)
    margin = a.qp_margin if kind == "QP" else a.ms_margin
    for p in sorted({p for p, _ in starts}):
        page = pdf.pages[p]
        im = page.to_image(resolution=72).original.convert("RGB")
        dr = ImageDraw.Draw(im)
        W, H = im.size
        dr.rectangle([0, 0, W * margin, H], outline=(0, 110, 255))
        top, bottom = content_box(page, kind, a)
        for yy in (top, bottom):
            dr.line([(0, yy), (W, yy)], fill=(0, 170, 0), width=1)
        for i, (pi, y) in enumerate(starts, 1):
            if pi == p:
                dr.line([(0, y), (W, y)], fill=(255, 0, 0), width=2)
                dr.text((W * 0.2, y - 12), f"Q{i}", fill=(255, 0, 0))
        im.save(d / f"{tag}_page{p + 1}.png")


# --------------------------------------------------------------------------- main
def parse_years(s: str) -> list[int]:
    out = []
    for part in s.split(","):
        part = part.strip()
        if "-" in part:
            lo, hi = part.split("-")
            out += list(range(int(lo), int(hi) + 1))
        elif part:
            out.append(int(part))
    return out


def get_starts(pdf, kind, key, year, overrides, a):
    ov = overrides.get(f"{key}/{year}/{kind}")
    if ov:
        return [(int(p) - 1, float(y)) for p, y in ov]
    return find_starts(pdf, kind, a)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--years", default="2019-2025", help="e.g. 2019-2025 or 2019,2022 (default 2019-2025)")
    ap.add_argument("--topics", default="mechanics,discrete")
    ap.add_argument("--out", default=".", help="folder that holds index.html (default: current folder)")
    ap.add_argument("--cache", default="pdfs", help="where downloaded PDFs are kept")
    ap.add_argument("--zoom", type=float, default=2.0, help="image sharpness: 2 = 144 dpi")
    ap.add_argument("--debug", action="store_true", help="save annotated pages to debug/ to check detection")
    ap.add_argument("--debug-dir", default="debug")
    ap.add_argument("--overrides", default="overrides.json", help="manual question start positions (optional)")
    # layout tuning (fractions of page size unless stated)
    ap.add_argument("--qp-margin", type=float, default=0.13, help="QP: question numbers sit left of this x fraction")
    ap.add_argument("--ms-margin", type=float, default=0.18, help="MS: question numbers sit left of this x fraction")
    ap.add_argument("--qp-top", type=float, default=0.055)
    ap.add_argument("--qp-bottom", type=float, default=0.935)
    ap.add_argument("--ms-top", type=float, default=0.07)
    ap.add_argument("--ms-bottom", type=float, default=0.93)
    ap.add_argument("--qp-first-page", type=int, default=1, help="0-based page to start looking for Q1 (skips cover)")
    ap.add_argument("--pad-qp", type=float, default=14, help="points kept above a QP question number")
    ap.add_argument("--pad-ms", type=float, default=5, help="points kept above a MS row")
    ap.add_argument("--collapse-over", type=float, default=130,
                    help="blank gaps taller than this many points are shortened (0 = never)")
    ap.add_argument("--keep-gap", type=float, default=70, help="...to this many points")
    a = ap.parse_args()

    out = Path(a.out)
    cache = Path(a.cache)
    ov_path = Path(a.overrides)
    overrides = json.loads(ov_path.read_text()) if ov_path.exists() else {}
    years = parse_years(a.years)
    manifest = {"generated": datetime.date.today().isoformat(), "topics": {}}

    for key in [t.strip() for t in a.topics.split(",") if t.strip()]:
        name = TOPICS[key]
        entries = []
        print(f"\n== {name} ==")
        for year in years:
            qp_path = fetch(name, year, "QP", cache)
            if not qp_path:
                print(f"{year}: skipped (no question paper)")
                continue
            with pdfplumber.open(qp_path) as qpdf:
                starts = get_starts(qpdf, "QP", key, year, overrides, a)
                if not starts:
                    print(f"{year}: ! no questions detected in the question paper - see README (overrides)")
                    continue
                if a.debug:
                    dump_debug(qpdf, starts, "QP", a, f"{key}_{year}_QP")
                qres = cut_all(qpdf, starts, "QP", a, out / "q" / key, f"q/{key}", year)

            msres = {}
            ms_path = fetch(name, year, "MS", cache)
            if ms_path:
                with pdfplumber.open(ms_path) as mpdf:
                    mstarts = get_starts(mpdf, "MS", key, year, overrides, a)
                    if a.debug and mstarts:
                        dump_debug(mpdf, mstarts, "MS", a, f"{key}_{year}_MS")
                    if mstarts:
                        msres = cut_all(mpdf, mstarts, "MS", a, out / "ms" / key, f"ms/{key}", year)

            total = sum(q["marks"] or 0 for q in qres.values())
            note = "" if len(msres) == len(qres) else "   <-- check: question and mark scheme counts differ"
            print(f"{year}: {len(qres)} questions ({total} marks), {len(msres)} mark scheme sections{note}")

            for n, q in sorted(qres.items()):
                m = msres.get(n)
                entries.append({
                    "id": f"{key}-{year}-q{n}",
                    "year": year,
                    "number": n,
                    "marks": q["marks"],
                    "q": q["src"], "qSize": q["size"],
                    "ms": m["src"] if m else None, "msSize": m["size"] if m else None,
                    "paperUrl": pdf_url(name, year, "QP"),
                    "msUrl": pdf_url(name, year, "MS"),
                })
        manifest["topics"][key] = {"label": name, "questions": entries}

    out.mkdir(parents=True, exist_ok=True)
    (out / "questions.json").write_text(json.dumps(manifest, indent=1))
    count = sum(len(t["questions"]) for t in manifest["topics"].values())
    print(f"\nWrote {out / 'questions.json'} with {count} questions.")
    if a.debug:
        print(f"Debug pages saved in {a.debug_dir}/ (red = question starts, green = crop limits, blue = number margin).")


if __name__ == "__main__":
    main()
