"""Fine 2%-grid render of one source page band, for placing exact crop boxes.

  python fgrid.py --src <folder with today's PDFs> --work <work folder> PAPER PAGE Y0 Y1
  e.g. python fgrid.py --src ... --work ... HT 16 40 100   -> <work>/check/f_HT16.jpg

Red lines every 10%, blue every 2%. Read x/y in page percent and put them in clips.txt.
"""
import argparse, glob, os
import pymupdf as fitz
from PIL import Image, ImageDraw, ImageFont

ap = argparse.ArgumentParser()
ap.add_argument("--src", required=True); ap.add_argument("--work", required=True)
ap.add_argument("paper"); ap.add_argument("page", type=int); ap.add_argument("y0", type=float); ap.add_argument("y1", type=float)
A = ap.parse_args()
fn = [f for f in sorted(glob.glob(os.path.join(A.src, "*.pdf")))
      if os.path.basename(f).upper().startswith(A.paper) and not os.path.basename(f).lower().startswith("munchy")
      and not (A.paper == "TH" and os.path.basename(f).upper().startswith("THE M"))][0]
p = fitz.open(fn)[A.page - 1]
z = 1400 / p.rect.width
pix = p.get_pixmap(matrix=fitz.Matrix(z, z))
im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples); W, H = im.size
dr = ImageDraw.Draw(im); fo = ImageFont.load_default(size=16)
for k in range(0, 101, 2):
    c = (255, 0, 0) if k % 10 == 0 else (120, 170, 255)
    dr.line([(W * k / 100, 0), (W * k / 100, H)], fill=c); dr.line([(0, H * k / 100), (W, H * k / 100)], fill=c)
    if k % 10 == 0:
        for yy in range(int(H * A.y0 / 100), int(H * A.y1 / 100), 250): dr.text((W * k / 100 + 2, yy), str(k), fill="red", font=fo)
        for xx in range(0, W, 300): dr.text((xx, H * k / 100 + 2), str(k), fill="red", font=fo)
os.makedirs(os.path.join(A.work, "check"), exist_ok=True)
out = os.path.join(A.work, "check", f"f_{A.paper}{A.page}.jpg")
im.crop((0, int(H * A.y0 / 100), W, int(H * A.y1 / 100))).save(out, quality=70)
print(out)
