"""Exploratory native experiment only; does not claim a production WASM fix."""
import argparse, json
from pathlib import Path
import fitz
from run import SCAN_RECT, OCR, KEEP, embedded_red_pixels, black, green, pixel, text_has, text_gone, payload_has, sha
ap=argparse.ArgumentParser(); ap.add_argument('--input',type=Path,required=True); ap.add_argument('--output',type=Path,required=True); a=ap.parse_args()
a.output.mkdir(parents=True,exist_ok=True)
if any(a.output.iterdir()): ap.error('output directory must be empty')
rows=[]
for mode in (1,2):
    path=a.output/f'images-{mode}.pdf'
    with fitz.open(a.input) as d:
        p=d[0]; p.add_redact_annot(fitz.Rect(SCAN_RECT),fill=(0,0,0),cross_out=False)
        p.apply_redactions(images=mode,graphics=2,text=0)
        d.save(path,garbage=3,deflate=True)
    rows.append({'images':mode,'sha256':sha(path),'target_black':black(pixel(path,70,80)),'red_absent_in_all_image_xobjects':not embedded_red_pixels(path),'outside_green_preserved':green(pixel(path,240,180)),'unrelated_text_preserved':text_has(path,KEEP),'ocr_sentinel_removed':text_has(a.input,OCR) and text_gone(path,OCR) and not payload_has(path,OCR)})
report={'scope':'native MuPDF 1.26.12 only; synthetic single scan; not production WASM','results':rows}
(a.output/'report.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
