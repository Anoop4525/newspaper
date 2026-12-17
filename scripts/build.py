"""The Munchy News - build script.

  python build.py --src <folder with today's 5 PDFs> --work <work folder> --date "28 October 2026"
  python build.py ... --qa HT,TOI      # only crop clippings of these papers and write QA sheets

<work> must contain clips.txt (one clipping per line).
"""
import pymupdf as fitz, io, itertools, json, sys, os, glob, argparse, datetime, csv, hashlib, re
from PIL import Image, ImageDraw, ImageFont
import numpy as np
from collections import Counter

ap = argparse.ArgumentParser()
ap.add_argument("--src", required=True)
ap.add_argument("--work", required=True)
ap.add_argument("--date", required=True, help='e.g. "28 October 2026"')
ap.add_argument("--qa", default="", help="comma list of papers: write clip QA sheets and stop")
ap.add_argument("--qa-match", default="", help="Only review changed headlines matching this regular expression")
ap.add_argument("--maxpages", type=int, default=60)
A = ap.parse_args()
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(A.src, "")
WORK = os.path.join(A.work, "")
os.makedirs(WORK + "check", exist_ok=True)
D = datetime.datetime.strptime(A.date, "%d %B %Y")
DATE = D.strftime("%d %B %Y").upper().lstrip("0")
WEEKDAY = D.strftime("%A").upper()
OUT = WORK + 'draft.pdf'


def find_sources():
    """Map paper codes to today's files by filename prefix (DB, HT, IE, TH, TOI)."""
    found = {}
    for f in sorted(glob.glob(SRC + "*.pdf")):
        b = os.path.basename(f)
        if b.lower().startswith(("munchy", "prototype")): continue
        for code in ("TOI", "DB", "HT", "IE", "TH"):
            if b.upper().startswith(code) and code not in found:
                found[code] = b; break
    return found
FILES = find_sources()
NAMES = {"DB": "Dainik Bhaskar", "HT": "Hindustan Times", "IE": "The Indian Express", "TH": "The Hindu", "TOI": "The Times of India"}
CATS = [("TOP", "Top News"), ("POL", "Political"), ("TECH", "Tech"),
        ("OPI", "Opinions"), ("LAW", "Law & Order - Crime & Law"), ("SPO", "Sports"), ("ENT", "Entertainment"),
        ("FIN", "Finance"), ("INT", "International"), ("ENV", "Environment"), ("SUR", "Surveys and Reports"), ("CRE", "Creatives & Exclusives")]
MAXPAGES = A.maxpages
JPEG_Q = 38
PX_PER_PAGEW = 1650          # pixel width a full source page is rendered at
MIN_R = 0.85                 # min readability for 4-up; relative to 595pt-wide source page

FIXED_BOXES = set()
FIX, DROP, TOPS, MASKS = {}, [], [], {}


def load():
    rows = []
    for ln in open(WORK + "clips.txt", encoding="utf-8"):
        if not ln.strip() or ln.startswith("#"): continue
        parts = ln.rstrip("\n").split("|")
        if parts[2].startswith("#"):   # SRC|page|#A3+A4|CAT|pri|headline (empty fields in between are ignored)
            s, p, x0 = parts[:3]
            rest = [x for x in parts[3:] if x != ""]
            c, pri, h = rest[0], rest[1], "|".join(rest[2:])
            y0 = x1 = y1 = "0"
        else:
            s, p, x0, y0, x1, y1, c, pri, h = ln.rstrip("\n").split("|", 8)
        if s not in FILES: continue
        if x0.startswith("#"):     # candidate ids from autoboxes.py, e.g. #A3+A4
            bj = json.load(open(f"{WORK}boxes/{s}_{int(p):02d}.json", encoding="utf-8"))
            bs = [bj[k.strip().lstrip("#")] for k in x0.split("+")]
            x0, y0 = min(b[0] for b in bs), min(b[1] for b in bs)
            x1, y1 = max(b[2] for b in bs), max(b[3] for b in bs)
            FIXED_BOXES.add((s, int(p), (float(x0), float(y0), float(x1), float(y1))))
        r = dict(src=s, page=int(p), box=[float(x0), float(y0), float(x1), float(y1)], cat=c, pri=int(pri), head=h)
        if not os.environ.get("MUNCHY_AUTO_SNAP"):
            FIXED_BOXES.add((s, int(p), tuple(r["box"])))
        fx = [v for k, v in FIX.items() if r["src"] == k[0] and r["page"] == k[1] and r["head"].startswith(k[2])]
        if fx and fx[0] == "drop": r["fixdrop"] = True
        elif fx: r["box"] = fx[0]; FIXED_BOXES.add((s, int(p), tuple(fx[0])))
        rows.append(r)
    return rows

def match(r, key):
    return r["src"] == key[0] and r["page"] == key[1] and r["head"].startswith(key[2])

docs = {k: fitz.open(SRC + v) for k, v in FILES.items()}
pagecache = {}

def page_img(src, pno):
    k = (src, pno)
    if k not in pagecache:
        if len(pagecache) > 6: pagecache.clear()
        pg = docs[src][pno - 1]
        z = PX_PER_PAGEW / pg.rect.width
        pix = pg.get_pixmap(matrix=fitz.Matrix(z, z), colorspace=fitz.csRGB)
        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        g = np.asarray(im.convert("L"))
        lines = []
        if src == "TH":  # only The Hindu has a text layer aligned with the rendered page (HT/TOI/IE layers are offset OCR)
            sizes = Counter()
            for b in pg.get_text("dict")["blocks"]:
                for l in b.get("lines", []):
                    if l["dir"][0] < 0.99: continue          # skip rotated text
                    txt = "".join(s["text"] for s in l["spans"]).strip()
                    if not txt: continue
                    sz = max(s["size"] for s in l["spans"])
                    for s_ in l["spans"]: sizes[round(s_["size"], 1)] += len(s_["text"])
                    lines.append([v * z for v in l["bbox"]] + [sz])
            body = sizes.most_common(1)[0][0] if sizes else 1
            lines = [l[:4] + [l[4] >= 1.8 * body] for l in lines]
        if len(pagecache) >= 3: pagecache.pop(next(iter(pagecache)))
        pagecache[k] = (im, g, lines)
    return pagecache[k]

import re
def headline_box(src, pno, head, box):
    """Locate the printed headline on the page from its first words; return its box in page percent."""
    pg = docs[src][pno - 1]
    W, H = pg.rect.width, pg.rect.height
    words = re.sub(r"\(.*?\)", "", head).replace("+", " ").split()
    for n in (5, 4, 3):
        if len(words) < n: continue
        hits = pg.search_for(" ".join(words[:n]))
        if not hits: continue
        cx, cy = (box[0] + box[2]) / 2 / 100 * W, box[1] / 100 * H
        hits = [h for h in hits if h.height > 9 * (W / 1000)]  # headline-sized type only
        if not hits: continue
        h0 = min(hits, key=lambda r: abs(r.y0 - cy) + 0.5 * abs((r.x0 + r.x1) / 2 - cx))
        if abs(h0.y0 - cy) > 0.12 * H: continue
        # gather the rest of the headline: same-size lines directly below/beside
        r = fitz.Rect(h0)
        for b in pg.get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                lb = fitz.Rect(l["bbox"])
                if abs(lb.y0 - h0.y0) < 0.3 * h0.height and lb.x0 <= h0.x0 + 2 and lb.x1 >= h0.x1 - 2:
                    r |= lb
        for b in pg.get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                lb = fitz.Rect(l["bbox"])
                if not "".join(sp["text"] for sp in l["spans"]).strip(): continue
                if abs(lb.height - h0.height) < 0.3 * h0.height and r.y1 - 2 <= lb.y0 < r.y1 + 0.6 * h0.height                         and lb.x0 < r.x1 - 2 and lb.x1 > r.x0 + 2:
                    r |= lb
        return [r.x0 / W * 100, r.y0 / H * 100, r.x1 / W * 100, r.y1 / H * 100]
    return None

def box_fixed(src, pno, box): return (src, pno, tuple(box)) in FIXED_BOXES

def frac_in(l, x0, y0, x1, y1):
    lx0, ly0, lx1, ly1 = l[:4]
    ix = max(0, min(x1, lx1) - max(x0, lx0)); iy = max(0, min(y1, ly1) - max(y0, ly0))
    a = (lx1 - lx0) * (ly1 - ly0)
    return ix * iy / a if a > 0 else 0

def gutters(prof, minrun, rule_max):
    """centres of blank runs (or thin printed rules) in an ink profile"""
    n = len(prof); out = []; i = 0
    blank = prof < 0.004
    rule = prof > 0.55
    while i < n:
        if blank[i]:
            j = i
            while j < n and blank[j]: j += 1
            if j - i >= minrun or i == 0 or j == n: out.append((i + j) // 2)
            i = j
        elif rule[i]:
            j = i
            while j < n and rule[j]: j += 1
            if j - i <= rule_max: out.append((i + j) // 2)
            i = j
        else: i += 1
    return out

def gutter_snap(src, pno, box, xs=True):
    """For pages whose boxes were estimated by eye: move every edge onto the nearest real gutter,
    and push a side edge outward while a headline still runs through it."""
    im, g, _ = page_img(src, pno)
    W, H = im.size
    ink = g < 150
    x0, y0, x1, y1 = [int(v) for v in (box[0] / 100 * W, box[1] / 100 * H, box[2] / 100 * W, box[3] / 100 * H)]
    for _ in range(2):
        prof = ink[y0:y1, :].mean(axis=0)
        gs = gutters(prof, int(0.005 * W), 5)
        def near(x, lo, hi):
            c = [v for v in gs if lo <= v <= hi]
            return min(c, key=lambda v: abs(v - x)) if c else x
        nx0 = near(x0, x0 - 0.07 * W, x0 + 0.05 * W)
        nx1 = near(x1, x1 - 0.05 * W, x1 + 0.07 * W)
        band = slice(y0, y0 + max(int(0.035 * H), int(0.12 * (y1 - y0))))
        for _k in range(3):   # headline still crossing the edge -> next gutter outward
            if ink[band, max(nx1 - 4, 0):nx1 + 1].mean() > 0.03:
                c = [v for v in gs if nx1 + 3 < v <= nx1 + 0.15 * W]
                if c: nx1 = min(c)
            if ink[band, nx0:nx0 + 5].mean() > 0.03:
                c = [v for v in gs if nx0 - 0.15 * W <= v < nx0 - 3]
                if c: nx0 = max(c)
        if xs: x0, x1 = nx0, nx1
        prof = ink[:, x0:x1].mean(axis=1)
        gs = gutters(prof, int(0.003 * H), 5)
        def neary(y, lo, hi):
            c = [v for v in gs if lo <= v <= hi]
            return min(c, key=lambda v: abs(v - y)) if c else y
        y0 = neary(y0, y0 - (0.04 if xs else 0.004) * H, y0 + 0.025 * H)
        y1 = neary(y1, y1 - 0.025 * H, y1 + 0.04 * H)
    return [x0 / W * 100, y0 / H * 100, x1 / W * 100, y1 / H * 100]

def snap(src, pno, box, head=""):
    """Turn a percent box into a pixel crop that keeps whole headlines and never slices a text line."""
    fixed = box_fixed(src, pno, box)
    if fixed:
        pass
    elif src in ("HT", "TOI") and len(docs[src][pno - 1].get_text()) > 200:
        hb = headline_box(src, pno, head, box)
        if hb:
            box = [hb[0] - 0.4, max(box[1], hb[1] - 1.3) if box[1] < hb[1] else hb[1] - 0.4, hb[2] + 0.4, box[3]]
            box = gutter_snap(src, pno, box, xs=False)
        else:
            box = gutter_snap(src, pno, box)
    else:  # DB, IE and any image-only scan: boxes are drawn by eye, only settle the bottom edge on a gutter
        box = gutter_snap(src, pno, box, xs=False) if src != "IE" else box
    im, g, lines = page_img(src, pno)
    W, H = im.size
    x0, y0, x1, y1 = box[0] / 100 * W, box[1] / 100 * H, box[2] / 100 * W, box[3] / 100 * H
    ox0, oy0, ox1, oy1 = x0, y0, x1, y1
    # A FIX box is an exact, visually-verified crop: never auto-adjust it from text-line
    # positions (TOI/HT OCR layers are offset from the render and would corrupt it).
    heads = [] if fixed else [l for l in lines if l[4]]
    body = [] if fixed else [l for l in lines if not l[4]]
    # 1) headlines touching the frame are always included whole
    for _ in range(2):
        for l in heads:
            if frac_in(l, x0, y0, x1, y1) > 0.2:
                x0, y0, x1, y1 = min(x0, l[0]), min(y0, l[1]), max(x1, l[2]), max(y1, l[3])
    # 2) a large headline sitting in the bottom of the frame belongs to the next story
    bh = y1 - y0
    nxt = [l for l in heads if frac_in(l, x0, y0, x1, y1) > 0.8 and l[1] > y0 + 0.85 * bh and l[1] > y0 + 0.2 * bh]
    if nxt: y1 = min(l[1] for l in nxt) - 4
    # 3) body lines mostly inside are completed (bounded growth); slivers of neighbouring columns are trimmed
    cap = 0.012 * H
    for l in body:
        f = frac_in(l, x0, y0, x1, y1)
        inside = l[0] >= x0 and l[2] <= x1 and l[1] >= y0 and l[3] <= y1
        if f > 0.6 and not inside:
            x0, y0 = max(min(x0, l[0]), ox0 - cap), max(min(y0, l[1]), oy0 - cap)
            x1, y1 = min(max(x1, l[2]), ox1 + cap), min(max(y1, l[3]), oy1 + cap)
    bw = x1 - x0
    for l in body:
        f = frac_in(l, x0, y0, x1, y1)
        vin = max(0, min(oy1, l[3]) - max(oy0, l[1])) / max(1e-6, l[3] - l[1])  # vs. the drawn box
        if 0 < f <= 0.6 and vin > 0.8 and (l[2] - l[0]) < 0.45 * bw:  # only true side slivers, not lines grazing top/bottom
            if l[0] < x0 < l[2] and l[2] - x0 < 0.25 * bw: x0 = l[2] + 2
            elif l[0] < x1 < l[2] and x1 - l[0] < 0.25 * bw: x1 = l[0] - 2
    x0, y0, x1, y1 = map(int, (max(0, x0), max(0, y0), min(W, x1), min(H, y1)))
    ink = g < 160
    # 3b) a headline running past a side edge: follow it to the next real gutter
    band = slice(y0, min(y1, y0 + max(int(0.06 * H), int(0.15 * (y1 - y0)))))
    run = int(0.009 * W)
    def extend(x, step):
        if ink[band, max(0, min(W - 1, x))].mean() < 0.02: return x
        blank = 0; xx = x
        for _ in range(int(0.12 * W)):
            xx += step
            if xx <= 0 or xx >= W - 1: return xx
            blank = blank + 1 if ink[band, xx].mean() < 0.002 else 0
            if blank >= run: return xx - step * blank
        return x
    pass  # side extension disabled: boxes are verified visually instead
    # 4) settle each edge on the nearest blank row/column
    def blank_row(y): return ink[y, x0:x1].mean() < 0.004
    def blank_col(x): return ink[y0:y1, x].mean() < 0.004
    lim = 0 if fixed else int(0.012 * H)
    for d in range(lim):
        if y0 - d <= 0 or blank_row(y0 - d): y0 = max(0, y0 - d - 2); break
    for d in range(lim):
        if y1 + d >= H - 1 or blank_row(y1 + d): y1 = min(H, y1 + d + 2); break
    limx = 0 if fixed else int(0.012 * W)
    for d in range(limx):
        if x0 - d <= 0 or blank_col(x0 - d): x0 = max(0, x0 - d - 2); break
    for d in range(limx):
        if x1 + d >= W - 1 or blank_col(x1 + d): x1 = min(W, x1 + d + 2); break
    result = im.crop((x0, y0, x1, y1))
    # Retain the checked source geometry; thumbnails are for layout, not output.
    source_rect = docs[src][pno - 1].rect
    clip = [x0 / W * source_rect.width, y0 / H * source_rect.height,
            x1 / W * source_rect.width, y1 / H * source_rect.height]
    result.info['parts'] = [(src, pno, clip, [0, 0, result.width, result.height])]
    return result

_snap_uncached = snap
def snap(src, pno, box, head):
    """Reuse same-edition crops; source or geometry changes invalidate only that crop."""
    st = os.stat(SRC + FILES[src])
    payload = [4, src, st.st_size, st.st_mtime_ns, pno, box, head,
               PX_PER_PAGEW, (src, pno, tuple(box)) in FIXED_BOXES,
               MASKS.get((src, pno), [])]
    key = hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()
    folder = os.path.join(WORK, 'crop_cache'); os.makedirs(folder, exist_ok=True)
    fn = os.path.join(folder, key[:32])
    if os.path.exists(fn + '.json') and os.path.exists(fn + '.png'):
        im = Image.open(fn + '.png').convert('RGB')
        parts = json.load(open(fn + '.json', encoding='utf-8'))
        im.info['parts'] = [(s, p, fitz.Rect(c), b) for s, p, c, b in parts]
        return im
    im = _snap_uncached(src, pno, box, head)
    for s, p, clip, b in im.info['parts']:
        clip = fitz.Rect(clip)
        pg = docs[s][p-1]
        dr = ImageDraw.Draw(im)
        for m in MASKS.get((s, p), []):
            rr = fitz.Rect(m[0]*pg.rect.width/100,m[1]*pg.rect.height/100,
                           m[2]*pg.rect.width/100,m[3]*pg.rect.height/100) & clip
            if not rr.is_empty:
                dr.rectangle([(rr.x0-clip.x0)*im.width/clip.width,
                              (rr.y0-clip.y0)*im.height/clip.height,
                              (rr.x1-clip.x0)*im.width/clip.width,
                              (rr.y1-clip.y0)*im.height/clip.height], fill='white')
    im.save(fn + '.png')
    with open(fn + '.json', 'w', encoding='utf-8') as f:
        json.dump([(s,p,list(c),b) for s,p,c,b in im.info['parts']], f)
    return im

def compose(main, conts):
    """Attach jump-page continuations at the same pixel scale (beside or below, whichever packs tighter)."""
    if not conts: return main
    tag_h = 26
    def stack_below(a, b):
        w = max(a.width, b.width); out = Image.new("RGB", (w, a.height + b.height + tag_h), "white")
        out.paste(a, (0, 0)); out.paste(b, (0, a.height + tag_h)); return out, (0, a.height, w, tag_h)
    def beside(a, b):
        h = max(a.height, b.height); out = Image.new("RGB", (a.width + b.width + tag_h, h), "white")
        out.paste(a, (0, 0)); out.paste(b, (a.width + tag_h, 0)); return out, (a.width, 0, tag_h, h)
    img = main
    for c in conts:
        o1, t1 = stack_below(img, c); o2, t2 = beside(img, c)
        w1 = 1 - (img.width * img.height + c.width * c.height) / (o1.width * o1.height)
        w2 = 1 - (img.width * img.height + c.width * c.height) / (o2.width * o2.height)
        old = img
        img, t = (o1, ("h", t1)) if w1 <= w2 else (o2, ("v", t2))
        dx, dy = (0, old.height + tag_h) if t[0] == 'h' else (old.width + tag_h, 0)
        img.info['parts'] = list(old.info.get('parts', [])) + [
            (src, pn, clip, [b[0]+dx, b[1]+dy, b[2]+dx, b[3]+dy])
            for src, pn, clip, b in c.info.get('parts', [])]
        # draw a light "continued" divider
        from PIL import ImageDraw
        dr = ImageDraw.Draw(img); kind, (tx, ty, tw, th) = t
        if kind == "h":
            dr.rectangle([tx, ty + 6, tx + tw, ty + th - 6], fill=(235, 235, 235))
            dr.text((tx + 8, ty + 7), "CONTINUED FROM SOURCE JUMP PAGE  >>", fill=(150, 30, 30))
        else:
            dr.rectangle([tx + 6, ty, tx + tw - 6, ty + th], fill=(235, 235, 235))
    return img

# ---------------- select ----------------
rows = load()
conts = [r for r in rows if r["cat"] == "CONT"]
arts = [r for r in rows if r["cat"] != "CONT" and not any(match(r, k) for k in DROP) and not r.get("fixdrop")]
dropped_qa = [r for r in rows if r.get("fixdrop")]
dropped_dup = [r for r in rows if r["cat"] != "CONT" and any(match(r, k) for k in DROP)]
for r in arts:
    if any(match(r, k) for k in TOPS): r["cat"] = "TOP"; r["pri"] = 0
for r in arts:
    r["conts"] = [c for c in conts if c["head"] == r["head"]]
catorder = {c: i for i, (c, _) in enumerate(CATS)}

def readability(r, wpt):  # displayed width vs. 595pt-normalised source width
    return wpt / (r["fw"] * 595)

if A.qa:
    arts = [a for a in arts if a["src"] in A.qa.split(",")]
    if A.qa_match: arts = [a for a in arts if re.search(A.qa_match, a['head'])]
print("building clip images...", file=sys.stderr)
for i, r in enumerate(arts):
    im = snap(r["src"], r["page"], r["box"], r["head"])
    r["fw"] = im.width / PX_PER_PAGEW
    cs = []
    for c in r["conts"]:
        cs.append(snap(c["src"], c["page"], c["box"], c["head"]))
    r["img"] = compose(im, cs)
    r["fw"] = r["img"].width / PX_PER_PAGEW
    r["id"] = f"M{i+1:03d}"

if A.qa:
    f = ImageFont.load_default(size=15); TH_ = 330; th = []
    for r in arts:
        im = r["img"].copy(); im.thumbnail((520, TH_))
        c = Image.new("RGB", (im.width + 4, TH_ + 20), "white"); c.paste(im, (2, 20))
        d = ImageDraw.Draw(c); d.rectangle([0, 0, c.width - 1, c.height - 1], outline="red")
        d.text((3, 2), f'{r["src"]}{r["page"]} {r["head"][:28]}', fill="red", font=f)
        th.append(c)
    row, rows, x, SW = [], [], 0, 1900
    for t in th:
        if x + t.width > SW: rows.append(row); row = []; x = 0
        row.append(t); x += t.width + 4
    rows.append(row)
    tag = 'changed' if A.qa_match else A.qa.replace(",", "")
    for si in range(0, len(rows), 4):
        sh = Image.new("RGB", (SW, (TH_ + 24) * 4), "grey")
        for ri, rw in enumerate(rows[si:si + 4]):
            x = 0
            for t in rw: sh.paste(t, (x, ri * (TH_ + 24))); x += t.width + 4
        sh.save(f"{WORK}check/clips_{tag}_{si // 4:02d}.jpg", quality=70)
    print("QA sheets:", (len(rows) + 3) // 4, "in", WORK + "check", file=sys.stderr)
    sys.exit(0)

# ---------------- layout ----------------
PW, PH = 842, 1191
ML, MR = 26, 26
TOPY, BOTY = 118, 1148
GAP = 12
CAP = 11
CW, CH = PW - ML - MR, BOTY - TOPY

def rows_layout(items, groups):
    """justified rows: items in a row share height and fill CW. returns rects, min readability"""
    rects = []; y = 0; idx = 0; rowspecs = []
    for gsz in groups:
        g = items[idx:idx + gsz]; idx += gsz
        ars = [it["img"].width / it["img"].height for it in g]
        avail = CW - GAP * (len(g) - 1)
        h = avail / sum(ars)
        rowspecs.append((g, ars, h))
    total = sum(h + CAP for _, _, h in rowspecs) + GAP * (len(rowspecs) - 1)
    s = min(1.0, (CH - CAP * len(rowspecs) - GAP * (len(rowspecs) - 1)) / sum(h for _, _, h in rowspecs))
    used_w = None
    for g, ars, h in rowspecs:
        hh = h * s; x = 0
        rw = sum(a * hh for a in ars) + GAP * (len(g) - 1)
        x = (CW - rw) / 2
        for it, a in zip(g, ars):
            rects.append((it, fitz.Rect(ML + x, TOPY + y + CAP, ML + x + a * hh, TOPY + y + CAP + hh)))
            x += a * hh + GAP
        y += hh + CAP + GAP
    return rects

def cols_layout(items, groups):
    """justified columns: items in a column share width and fill CH."""
    colspecs = []; idx = 0
    for gsz in groups:
        g = items[idx:idx + gsz]; idx += gsz
        inv = [it["img"].height / it["img"].width for it in g]
        avail = CH - (GAP + CAP) * len(g) + GAP
        w = avail / sum(inv)
        colspecs.append((g, inv, w))
    s = min(1.0, (CW - GAP * (len(colspecs) - 1)) / sum(w for _, _, w in colspecs))
    rects = []
    tw = sum(w * s for _, _, w in colspecs) + GAP * (len(colspecs) - 1)
    x = (CW - tw) / 2
    for g, inv, w in colspecs:
        ww = w * s; y = 0
        for it, iv in zip(g, inv):
            rects.append((it, fitz.Rect(ML + x, TOPY + y + CAP, ML + x + ww, TOPY + y + CAP + iv * ww)))
            y += iv * ww + CAP + GAP
        x += ww + GAP
    return rects

def compositions(n):
    out = []
    def rec(rem, acc):
        if rem == 0: out.append(acc); return
        for k in (1, 2, 3):
            if k <= rem: rec(rem - k, acc + [k])
    rec(n, [])
    return out

def best_layout(items):
    best = None
    perms = itertools.permutations(items) if len(items) <= 4 else [items]
    for p in perms:
        for comp in compositions(len(p)):
            for fn in (rows_layout, cols_layout):
                rects = fn(list(p), comp)
                minr = min(readability(it, r.width) for it, r in rects)
                fill = sum(r.get_area() for _, r in rects) / (CW * CH)
                score = 0.6 * min(minr, 1.3) + fill
                if best is None or score > best[0]:
                    best = (score, minr, fill, rects)
    return best

def paginate(arts):
    pages = []
    for code, _ in CATS:
        items = sorted([a for a in arts if a["cat"] == code], key=lambda a: a["pri"])
        i = 0
        while i < len(items):
            for k in ((3,2,1) if code not in ("SPO","ENT","TOP") else (2,1)):
                chunk = items[i:i + k]
                if len(chunk) < k: continue
                b = best_layout(chunk)
                if b[1] >= MIN_R or k == 1:
                    pages.append((code, b)); i += k; break
    return pages

removed_space = []
pages = paginate(arts)
if len(pages)+1 > MAXPAGES: raise ValueError("Review priorities. More than 60 pages.")
print("pages:", len(pages) + 1, "articles:", len(arts), "per-page:", Counter(len(b[3]) for _, b in pages), file=sys.stderr)

# ---------------- draw ----------------
out = fitz.open()
logo = open(os.path.join(SKILL, "assets", "logo.png"), "rb").read()
RED = (0.86, 0.16, 0.18); INK = (0.08, 0.08, 0.08); GREY = (0.35, 0.35, 0.35)
total = len(pages) + 1

def header(pg):
    pg.draw_rect(fitz.Rect(0, 0, PW, 62), color=None, fill=(0, 0, 0))
    pg.insert_image(fitz.Rect(16, 4, 16 + 54 * 3.2, 58), stream=logo)
    pg.insert_text((PW - 26 - fitz.get_text_length("THE MUNCHY NEWS — DELHI EDITION", "hebo", 13), 30),
                   "THE MUNCHY NEWS — DELHI EDITION", fontname="hebo", fontsize=13, color=(1, 1, 1))
    t = DATE + "  ·  " + WEEKDAY
    pg.insert_text((PW - 26 - fitz.get_text_length(t, "helv", 9), 47), t, fontname="helv", fontsize=9, color=(0.8, 0.8, 0.8))
    pg.draw_rect(fitz.Rect(0, 62, PW, 65), color=None, fill=RED)

def footer(pg, n):
    pg.draw_line((ML, 1160), (PW - MR, 1160), color=(0.75, 0.75, 0.75), width=0.6)
    t = f"MUNCHY · BITE-SIZE NEWS   |   {DATE}   |   DELHI EDITION"
    pg.insert_text((ML, 1175), t, fontname="helv", fontsize=8, color=GREY)
    pn = f"{n:02d} / {total:02d}"
    pg.insert_text((PW - MR - fitz.get_text_length(pn, "helv", 8), 1175), pn, fontname="helv", fontsize=8, color=GREY)
    if n > 1:
        lt = "<< INDEX"
        x = PW / 2 - 20
        pg.insert_text((x, 1175), lt, fontname="hebo", fontsize=8, color=RED)
        pg.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(x - 4, 1165, x + 50, 1180), "page": 0})

catfirst = {}
cover = out.new_page(width=PW, height=PH)
inventory = []
for pi, (code, (score, minr, fill, rects)) in enumerate(pages):
    n = pi + 2
    pg = out.new_page(width=PW, height=PH)
    header(pg)
    num = [c for c, _ in CATS].index(code) + 1
    name = dict(CATS)[code]
    cont = code in catfirst
    catfirst.setdefault(code, n)
    pg.insert_text((ML, 92), f"{num:02d}", fontname="tibo", fontsize=22, color=RED)
    pg.insert_text((ML + 38, 92), name + ("  (contd.)" if cont else ""), fontname="tibo", fontsize=22, color=INK)
    pg.insert_text((ML + 38, 106), "ORIGINAL REPORTING · SOURCE CLIPPINGS", fontname="helv", fontsize=7.5, color=GREY)
    pg.draw_line((ML, 111), (PW - MR, 111), color=INK, width=1.2)
    for it, r in rects:
        img = it["img"]
        for src, pn, clip, b in img.info['parts']:
            dest = fitz.Rect(r.x0+b[0]/img.width*r.width, r.y0+b[1]/img.height*r.height,
                             r.x0+b[2]/img.width*r.width, r.y0+b[3]/img.height*r.height)
            source = docs[src][pn-1]; clip = fitz.Rect(clip)
            if src == 'TH':
                pg.show_pdf_page(dest, docs[src], pn-1, clip=clip)
            else:
                # TH has a clean vector layer: render it at a higher DPI with no chroma
                # subsampling so body text stays crisp; scans stay at the lighter setting.
                if src == 'TH':
                    ov, cap, q, ss = 3.0, 4200, 58, 0
                else:
                    ov, cap, q, ss = 2.5, 3600, 42, 2
                scale = min(ov * dest.width / clip.width, cap / source.rect.width)
                pix = source.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip,
                                        colorspace=fitz.csRGB, alpha=False)
                sharp = Image.frombytes('RGB', (pix.width,pix.height),pix.samples)
                for mask in MASKS.get((src,pn), []):
                    mr = fitz.Rect(mask[0]*source.rect.width/100, mask[1]*source.rect.height/100,
                                   mask[2]*source.rect.width/100, mask[3]*source.rect.height/100) & clip
                    if not mr.is_empty:
                        ImageDraw.Draw(sharp).rectangle(((mr.x0-clip.x0)*scale,(mr.y0-clip.y0)*scale,
                                                        (mr.x1-clip.x0)*scale,(mr.y1-clip.y0)*scale),fill='white')
                buf = io.BytesIO(); sharp.save(buf,'JPEG',quality=q,optimize=True,subsampling=ss)
                pg.insert_image(dest, stream=buf.getvalue())
        pg.draw_rect(r, color=(0.72, 0.72, 0.72), width=0.5)
        cap = f"{NAMES[it['src']]} · PDF p. {it['page']}"
        if it["conts"]:
            cap += " · continued p. " + ", ".join(str(c["page"]) for c in it["conts"])
        cap += f" · {it['id']}"
        fs = 7
        while fitz.get_text_length(cap, "helv", fs) > r.width and fs > 5: fs -= 0.5
        pg.insert_text((r.x0, r.y0 - 3), cap, fontname="helv", fontsize=fs, color=(0.23, 0.23, 0.23))
        inventory.append(dict(id=it["id"], src=NAMES[it["src"]], code=it["src"], page=it["page"], cat=name,
                              head=it["head"], out_page=n, conts=[c["page"] for c in it["conts"]],
                              readability=round(readability(it, r.width), 2), rect=list(r)))
    footer(pg, n)

# ---------------- cover ----------------
pg = out[0]
pg.draw_rect(fitz.Rect(0, 0, PW, 250), color=None, fill=(0, 0, 0))
pg.insert_image(fitz.Rect(40, 30, 40 + 170 * 3.2, 200), stream=logo)
pg.draw_rect(fitz.Rect(0, 250, PW, 256), color=None, fill=RED)
pg.insert_text((40, 300), "THE MUNCHY NEWS", fontname="tibo", fontsize=34, color=INK)
pg.insert_text((40, 326), "DELHI EDITION  ·  " + WEEKDAY + ", " + DATE, fontname="hebo", fontsize=12, color=RED)
pg.insert_text((40, 360), "The day, across the newspapers.", fontname="tiro", fontsize=20, color=INK)
srcline = "Compiled from: " + " · ".join(NAMES[k] for k in ("TH", "HT", "IE", "TOI", "DB") if k in FILES)
pg.insert_text((40, 384), srcline, fontname="helv", fontsize=9.5, color=GREY)
pg.insert_text((40, 398), f"{len(inventory)} original clippings · curated from the daily press · {total} pages",
               fontname="helv", fontsize=9.5, color=GREY)
pg.draw_line((40, 420), (PW - 40, 420), color=INK, width=1.5)
pg.insert_text((40, 450), "INDEX", fontname="hebo", fontsize=14, color=INK)
pg.insert_text((110, 450), "click a section to jump to it", fontname="helv", fontsize=9, color=GREY)
y = 488
from collections import Counter
cc = Counter(x["cat"] for x in inventory)
for i, (code, name) in enumerate(CATS):
    if code not in catfirst: continue
    p = catfirst[code]
    box = fitz.Rect(40, y - 26, PW - 40, y + 14)
    pg.draw_rect(box, color=(0.85, 0.85, 0.85), fill=(0.97, 0.97, 0.97), width=0.5)
    pg.insert_text((54, y), f"{i+1:02d}", fontname="tibo", fontsize=20, color=RED)
    pg.insert_text((100, y), name, fontname="tibo", fontsize=18, color=INK)
    meta = f"{cc[name]} articles   ·   page {p}"
    pg.insert_text((PW - 54 - fitz.get_text_length(meta, "helv", 10), y - 2), meta, fontname="helv", fontsize=10, color=GREY)
    pg.insert_link({"kind": fitz.LINK_GOTO, "from": box, "page": p - 1})
    y += 52
pg.insert_text((40, y + 10), "Each clipping is reproduced from its source page with the full headline, photographs and body text; "
               "where a story jumps to another page, the", fontname="helv", fontsize=8, color=GREY)
pg.insert_text((40, y + 21), "continuation is attached to the same clipping. Source and page number are printed above every clipping.",
               fontname="helv", fontsize=8, color=GREY)
footer(pg, 1)
out.set_toc([[1, "Index", 1]] + [[1, dict(CATS)[c], catfirst[c]] for c, _ in CATS if c in catfirst])
out.set_metadata({"title": "The Munchy News — Delhi Edition — " + A.date, "author": "Munchy"})
out.save(OUT, garbage=4, deflate=True)
json.dump(dict(inventory=inventory, catfirst=catfirst, total=total,
               dropped_qa=[dict(src=r["src"], page=r["page"], head=r["head"]) for r in dropped_qa],
               dropped_dup=[dict(src=r["src"], page=r["page"], head=r["head"]) for r in dropped_dup],
               removed_space=[dict(src=r["src"], page=r["page"], head=r["head"], cat=r["cat"], pri=r["pri"]) for r in removed_space]),
          open(WORK + "inventory.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("saved", OUT, os.path.getsize(OUT) / 1e6, "MB", file=sys.stderr)

# ---------------- inventory CSV + final page sheets for the mandatory visual check ----------------
base = WORK + f"Munchy {D.strftime('%d %b %Y')} - "
with open(base + "Article Inventory.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["ID", "Category", "Munchy page", "Source", "Source PDF page", "Continuation pages", "Headline",
                "Readability (1.0 = source size)"])
    for r in inventory:
        w.writerow([r["id"], r["cat"], r["out_page"], r["src"], r["page"], ",".join(map(str, r["conts"])), r["head"],
                    r["readability"]])
d = fitz.open(OUT)
for s0 in range(0, d.page_count, 6):
    ims = []
    for i in range(s0, min(s0 + 6, d.page_count)):
        p = d[i].get_pixmap(dpi=48); ims.append(Image.frombytes("RGB", (p.width, p.height), p.samples))
    w_, h_ = ims[0].size
    sh = Image.new("RGB", (w_ * 3, h_ * 2), "white")
    for k, im in enumerate(ims): sh.paste(im, ((k % 3) * w_, (k // 3) * h_))
    sh.save(f"{WORK}check/final_{s0 + 1:02d}.jpg", quality=72)
print("final page sheets in", WORK + "check", file=sys.stderr)
