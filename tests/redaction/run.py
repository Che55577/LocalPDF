#!/usr/bin/env python3
"""Real MuPDF tests. Native cross-check and browser/WASM are separate execution targets."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import xml.sax.saxutils as xml
import fitz
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
W, H = 360, 300
SECRET = 'SECRET_LATIN_9F7D'
KEEP = 'PUBLIC_KEEP_23A'
CJK = '\u6a5f\u5bc6\u6587\u4ef6\u7532'
CJK_KEEP = '\u516c\u958b\u689d\u6b3e\u4e59'
ATTACH = 'ATTACH_SECRET_0F52'
META = 'META_SECRET_8D14'
XMP = 'XMP_SECRET_12C9'
HISTORY = 'OLD_REVISION_SECRET_6BC2'
OCR = 'OCR_SECRET_5E3'
TEXT_RECT = [25, 24, 260, 60]
SCAN_RECT = [30, 40, 140, 130]
VECTOR_RECT = [40, 40, 95, 100]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def page(doc):
    return doc.new_page(width=W, height=H)


def add_text(p, text=SECRET, keep=KEEP):
    p.insert_text((30, 48), text, fontsize=16)
    p.insert_text((30, 190), keep, fontsize=14)


def generate(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for case in ('latin', 'cjk', 'scan', 'vector', 'attachment', 'metadata', 'history', 'multi'):
        path = folder / (case + '.pdf')
        with fitz.open() as d:
            p = page(d)
            if case == 'cjk':
                font = fitz.Font('cjk')
                p.insert_font(fontname='cjkfixture', fontbuffer=font.buffer)
                p.insert_text((30, 48), CJK, fontname='cjkfixture', fontsize=20)
                p.insert_text((30, 190), CJK_KEEP, fontname='cjkfixture', fontsize=20)
            elif case == 'scan':
                # A single scan image contains both sensitive and unrelated pixels.
                im = Image.new('RGB', (300, 200), 'white')
                draw = ImageDraw.Draw(im)
                draw.rectangle((10, 10, 115, 85), fill=(240, 20, 20))
                draw.rectangle((175, 110, 280, 190), fill=(15, 180, 40))
                b = io.BytesIO(); im.save(b, format='PNG')
                p.insert_image(fitz.Rect(20, 30, 320, 230), stream=b.getvalue())
                # Invisible OCR-style text layer inside the selected rectangle.
                p.insert_text((32, 70), OCR, fontsize=10, render_mode=3)
                p.insert_text((25, 270), KEEP, fontsize=12)
            elif case == 'vector':
                p.draw_rect(fitz.Rect(50, 55, 130, 85), color=None, fill=(1, 0, 0))
                p.draw_rect(fitz.Rect(220, 150, 280, 205), color=None, fill=(0, .8, 0))
                p.insert_text((25, 270), KEEP, fontsize=12)
            else:
                add_text(p)
                if case == 'multi':
                    p2 = page(d); add_text(p2, 'SECOND_SECRET_17A', 'SECOND_PUBLIC_79B')
                if case == 'attachment':
                    d.embfile_add('private.txt', ATTACH.encode(), filename='private.txt', desc='Synthetic attachment')
                if case == 'metadata':
                    d.set_metadata({'title': META, 'author': 'Synthetic author'})
                    d.set_xml_metadata('<?xpacket begin=""?><x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/" dc:description="'+xml.escape(XMP)+'"/></rdf:RDF></x:xmpmeta><?xpacket end="w"?>')
                if case == 'history':
                    d.set_metadata({'title': HISTORY})
            d.save(str(path), garbage=0, deflate=False)
        if case == 'history':
            with fitz.open(path) as d:
                d.set_metadata({'title': 'CURRENT_PUBLIC_TITLE'})
                d.saveIncr()
    return {p.stem: {'sha256': sha(p), 'bytes':p.stat().st_size} for p in sorted(folder.glob('*.pdf'))}


def poppler(path):
    p = subprocess.run(['pdftotext', '-enc', 'UTF-8', str(path), '-'], check=True, capture_output=True)
    return ''.join(p.stdout.decode('utf-8').split())


def canon(s):
    return ''.join(s.split())


def pdftext(path):
    with fitz.open(path) as d:
        return canon(''.join(p.get_text() for p in d))


def text_has(path, s):
    return canon(s) in poppler(path) and canon(s) in pdftext(path)


def text_gone(path, s):
    return canon(s) not in poppler(path) and canon(s) not in pdftext(path)


def all_payloads(path):
    """Scan bytes, reachable/unreachable xref objects, and decoded streams in latest revision.
    Not a full forensic parser for prior revisions; separate revision checks below.
    """
    raw = path.read_bytes()
    with fitz.open(path) as d:
        for i in range(1, d.xref_length()):
            obj = d.xref_object(i, compressed=False)
            raw += obj.encode('utf-8', 'replace')
            if d.xref_is_stream(i):
                raw += d.xref_stream(i)
        for name in d.embfile_names():
            raw += d.embfile_get(name)
    return raw


def payload_has(path, marker):
    b = all_payloads(path)
    encodings = ('utf-8','utf-16-be','utf-16-le')
    # Literal/hex bytes are common PDF encodings, not an exhaustive search.
    return any(x in b or x.hex().encode() in b.lower() for x in (marker.encode(e) for e in encodings))


def revisions(path):
    return len(re.findall(rb'(?m)^%%EOF\s*$', path.read_bytes()))


def full_rewrite(inp, out):
    # A nonincremental output must not contain the complete old file or a previous xref link.
    raw = out.read_bytes()
    with fitz.open(out) as d:
        prev = d.xref_get_key(-1,'Prev')[0]
    return revisions(out) == 1 and prev == 'null' and inp.read_bytes() not in raw


def pixel(path, x, y):
    with fitz.open(path) as d:
        pix=d[0].get_pixmap(alpha=False)
        return tuple(pix.pixel(x,y))[:3]


def black(rgb): return max(rgb) < 20

def green(rgb): return rgb[1]>100 and rgb[0]<50 and rgb[2]<80

def red(rgb): return rgb[0]>180 and rgb[1]<70 and rgb[2]<70


def image_count(path):
    with fitz.open(path) as d:
        return len(d[0].get_image_info())


def embedded_red_pixels(path):
    # Look inside all image XObjects, not just the final rendered page.
    with fitz.open(path) as d:
        for i in range(1, d.xref_length()):
            if d.xref_get_key(i, "Subtype")[1] != "/Image":
                continue
            pix = fitz.Pixmap(d, i)
            if pix.colorspace and pix.colorspace.n > 3:
                pix = fitz.Pixmap(fitz.csRGB, pix)
            im = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
            if any(red(rgb) for rgb in (im.get_flattened_data() if hasattr(im,'get_flattened_data') else im.getdata())):
                return True
    return False

def draw_has_red(path):
    with fitz.open(path) as d:
        return any(x.get('fill') and x['fill'][0]>.9 and x['fill'][1]<.1 and x['fill'][2]<.1 for x in d[0].get_drawings())


class Native:
    """Actual native engine, not LocalPDF or WASM. Same numeric redaction flags."""
    name = 'native-mupdf'
    def __init__(self, out): self.out=out; self.doc=None
    def open(self, path, scale=1.5):
        if self.doc: self.doc.close()
        self.doc=fitz.open(path)
    def mark(self, page, rect): self.doc[page].add_redact_annot(fitz.Rect(min(rect[0],rect[2]),min(rect[1],rect[3]),max(rect[0],rect[2]),max(rect[1],rect[3])), fill=(0,0,0), cross_out=False)
    def ink(self, page, rect):
        p=self.doc[page]; p.draw_line(fitz.Point(rect[0],rect[1]), fitz.Point(rect[2],rect[3]), color=(0,0,0), width=25)
    def save(self, *, overlay=False):
        if overlay:
            # Actual native incremental write to a private copy, never mutate the fixture.
            self.doc.saveIncr(); return Path(self.doc.name).read_bytes()
        for p in self.doc:
            if any(a.type[0] == fitz.PDF_ANNOT_REDACT for a in (p.annots() or [])):
                p.apply_redactions(images=1, graphics=2, text=0)
        # garbage=3: remove unused objects, compact and merge duplicate objects.
        return self.doc.tobytes(garbage=3, deflate=True)
    def close(self):
        if self.doc: self.doc.close(); self.doc=None


class Browser:
    """Actual production TS Editor in Chromium, actual canvas and synced WASM."""
    name = 'localpdf-wasm'
    def __init__(self, repo, out, executable):
        self.repo=repo; self.out=out; self.server=None; self.play=None; self.browser=None
        lock=json.loads((repo/'package-lock.json').read_text())
        installed=json.loads((repo/'node_modules/mupdf/package.json').read_text())
        pin=lock['packages']['node_modules/mupdf']['version']
        if pin!='1.28.0' or installed['version']!=pin:
            raise RuntimeError(f'expected pinned 1.28.0; lock={pin}, installed={installed["version"]}')
        # npm ci performs the project's postinstall and copies the actual WASM assets.
        self.provenance={'lock_mupdf':pin,'installed_mupdf':installed['version'], 'editor_sha256':sha(repo/'src/editor.ts'), 'loader_sha256':sha(repo/'src/mupdf.ts')}
        git=subprocess.run(['git','rev-parse','HEAD'],cwd=repo,capture_output=True,text=True)
        self.provenance['git_head']=git.stdout.strip() if git.returncode==0 else None
        for name in ('mupdf.js','mupdf-wasm.js','mupdf-wasm.wasm'):
            synced=repo/'public/mupdf'/name; dist=repo/'node_modules/mupdf/dist'/name
            if not synced.is_file() or sha(synced)!=sha(dist): raise RuntimeError(f'missing or mismatched WASM asset {name}; npm ci / npm run sync:mupdf required')
            self.provenance[name+'_sha256']=sha(synced)
        from playwright.sync_api import sync_playwright
        with socket.socket() as s: s.bind(('127.0.0.1',0)); port=s.getsockname()[1]
        self.url=f'http://127.0.0.1:{port}'
        log=open(out/'vite.log','w',encoding='utf-8'); self.log=log
        try:
            self.server=subprocess.Popen(['node',str(repo/'node_modules/vite/bin/vite.js'),'--host','127.0.0.1','--port',str(port),'--strictPort'],cwd=repo,stdout=log,stderr=subprocess.STDOUT)
            for _ in range(100):
                if self.server.poll() is not None: raise RuntimeError('Vite exited; see vite.log')
                try:
                    urllib.request.urlopen(self.url+'/tests/redaction/harness.html',timeout=1).close(); break
                except OSError: time.sleep(.2)
            else: raise RuntimeError('Vite not reachable')
            self.play=sync_playwright().start()
            opts={'headless':True,'args':['--no-sandbox']}
            if executable: opts['executable_path']=executable
            self.browser=self.play.chromium.launch(**opts)
            self.page=self.browser.new_page()
            self.errors=[]; self.wasm_responses=[]
            self.page.on('pageerror',lambda err:self.errors.append(str(err)))
            self.page.on('response',lambda r:self.wasm_responses.append({'url':r.url,'status':r.status}) if '.wasm' in r.url else None)
            self.page.goto(self.url+'/tests/redaction/harness.html')
            self.page.wait_for_function('window.redactionHarness !== undefined',timeout=15000)
        except Exception:
            self.close(); raise
    def open(self,path,scale=1.5): self.page.evaluate('([bytes,scale])=>window.redactionHarness.open(bytes,scale)',[list(path.read_bytes()),scale])
    def mark(self,page,rect): self.page.evaluate('([p,r])=>window.redactionHarness.mark(p,r)',[page,rect])
    def ink(self,page,rect): self.page.evaluate('([p,r])=>window.redactionHarness.ink(p,r)',[page,rect])
    def save(self,*,overlay=False): return bytes(self.page.evaluate('()=>window.redactionHarness.save()'))
    def close(self):
        if self.browser: self.browser.close(); self.browser=None
        if self.play: self.play.stop(); self.play=None
        if self.server:
            self.server.terminate()
            try: self.server.wait(timeout=5)
            except subprocess.TimeoutExpired: self.server.kill(); self.server.wait()
            self.server=None
        if hasattr(self,'log'): self.log.close()


def exercise(engine, inp, out):
    results=[]
    def check(id, category, purpose, fn):
        try:
            ok=bool(fn()); detail='criterion satisfied' if ok else 'criterion not satisfied'
            status='PASS' if ok else 'FAIL'
        except Exception as e:
            status='ERROR'; detail=f'{type(e).__name__}: {e}'
        results.append({'id':id,'category':category,'purpose':purpose,'status':status,'detail':detail})
    def case(name, rect=TEXT_RECT, scale=1.5, extra=None):
        engine.open(inp/(name+'.pdf'),scale)
        engine.mark(0,rect)
        if extra: engine.mark(*extra)
        dst=out/(name+'.pdf'); dst.write_bytes(engine.save()); return dst
    def run_case(name, fn):
        try: fn()
        except Exception as e:
            results.append({'id':name+'-EXEC','category':'execution','purpose':'execute fixture','status':'ERROR','detail':f'{type(e).__name__}: {e}'})
    def latin():
        src=inp/'latin.pdf'; dst=case('latin')
        check('T01','page','Latin positive control + independent extractors remove target and preserve public text',lambda:text_has(src,SECRET) and text_has(src,KEEP) and text_gone(dst,SECRET) and text_has(dst,KEEP))
        check('T02','page','Latin marker absent from raw/decoded latest-revision objects',lambda:text_gone(dst,SECRET) and not payload_has(dst,SECRET))
        check('T03','revision','first redaction export is a full rewrite',lambda:full_rewrite(src,dst))
    run_case('latin',latin)
    def cjk():
        src=inp/'cjk.pdf'; dst=case('cjk',scale=2.0)
        check('T04','page','embedded CJK target removed, other CJK text survives in both extractors',lambda:text_has(src,CJK) and text_has(src,CJK_KEEP) and text_gone(dst,CJK) and text_has(dst,CJK_KEEP))
    run_case('cjk',cjk)
    def scan():
        src=inp/'scan.pdf'; dst=case('scan',SCAN_RECT)
        check('T05','page','scan target pixels and invisible OCR sentinel removed; public text survives',lambda:red(pixel(src,70,80)) and embedded_red_pixels(src) and text_has(src,OCR) and black(pixel(dst,70,80)) and not embedded_red_pixels(dst) and text_gone(dst,OCR) and not payload_has(dst,OCR) and text_has(dst,KEEP))
        check('T06','fidelity','nonselected scan pixels survive (desired behavior; v0.3.0 removes whole touched image)',lambda:green(pixel(src,240,180)) and green(pixel(dst,240,180)))
    run_case('scan',scan)
    def vector():
        src=inp/'vector.pdf'; dst=case('vector',VECTOR_RECT)
        check('T07','page','touched red vector removed from drawing operators; untouched green vector survives',lambda:draw_has_red(src) and not draw_has_red(dst) and black(pixel(dst,65,70)) and green(pixel(src,250,175)) and green(pixel(dst,250,175)))
    run_case('vector',vector)
    def attachment():
        src=inp/'attachment.pdf'; dst=case('attachment')
        check('T08','page','page redaction succeeds even with embedded attachment',lambda:text_has(src,SECRET) and text_gone(dst,SECRET) and text_has(dst,KEEP))
        def no_attachment_secret():
            with fitz.open(src) as d: present=ATTACH.encode() in d.embfile_get('private.txt')
            return present and not payload_has(dst,ATTACH)
        check('T09','document-sanitization','attachment marker removed (stronger than page redaction)',no_attachment_secret)
    run_case('attachment',attachment)
    def metadata():
        src=inp/'metadata.pdf'; dst=case('metadata')
        check('T10','page','page target removed despite metadata',lambda:text_has(src,SECRET) and text_gone(dst,SECRET) and text_has(dst,KEEP))
        def info():
            with fitz.open(src) as d: before=d.metadata['title']==META
            with fitz.open(dst) as d: after=d.metadata['title']
            return before and META not in after and not payload_has(dst,META)
        def xmp():
            with fitz.open(src) as d: before=XMP in d.get_xml_metadata()
            with fitz.open(dst) as d: after=d.get_xml_metadata()
            return before and XMP not in after and not payload_has(dst,XMP)
        check('T11','document-sanitization','PDF Info metadata marker removed',info)
        check('T12','document-sanitization','XMP metadata marker removed',xmp)
    run_case('metadata',metadata)
    def history():
        src=inp/'history.pdf'; dst=case('history')
        check('T13','revision','preexisting incremental history discarded; old metadata marker gone',lambda:revisions(src)>=2 and HISTORY.encode() in src.read_bytes() and full_rewrite(src,dst) and not payload_has(dst,HISTORY) and text_gone(dst,SECRET) and text_has(dst,KEEP))
    run_case('history',history)
    def multi():
        src=inp/'multi.pdf'; dst=case('multi',extra=(1,[260,60,25,24]))
        check('T14','page','two pages, reverse-drag coordinates, both secrets removed and both controls preserved',lambda:all(text_has(src,x) and text_gone(dst,x) for x in (SECRET,'SECOND_SECRET_17A')) and all(text_has(dst,x) for x in (KEEP,'SECOND_PUBLIC_79B')))
    run_case('multi',multi)
    def overlay():
        src=inp/'latin.pdf'; temp=out/'overlay-input.pdf'; shutil.copyfile(src,temp)
        engine.open(temp); engine.ink(0,[30,40,255,40]); dst=out/'overlay.pdf'; dst.write_bytes(engine.save(overlay=True))
        check('T15','negative-control','ink/black overlay alone leaves text recoverable',lambda:text_has(src,SECRET) and text_has(dst,SECRET))
    run_case('overlay',overlay)
    if engine.name=='localpdf-wasm':
        def retry():
            src=inp/'history.pdf'; engine.open(src); engine.mark(0,TEXT_RECT)
            first=out/'retry-first.pdf'; first.write_bytes(engine.save())
            failed=False
            try: (out/'missing-directory'/'output.pdf').write_bytes(first.read_bytes())
            except FileNotFoundError: failed=True
            check('T16','retry','real filesystem failure occurred after first Editor.save',lambda:failed and text_gone(first,SECRET) and full_rewrite(src,first))
            second=out/'retry-second.pdf'; second.write_bytes(engine.save())
            check('T17','retry','same Editor save after failed write remains full rewrite and has no prior/target markers',lambda:failed and full_rewrite(src,second) and text_gone(second,SECRET) and not payload_has(second,SECRET) and not payload_has(second,HISTORY) and text_has(second,KEEP))
        run_case('retry',retry)
        check('T18','runtime','actual browser requested a successful WASM resource',lambda:any(x['status']==200 for x in engine.wasm_responses))
    else:
        def native_retry():
            src=inp/'history.pdf'; engine.open(src); engine.mark(0,TEXT_RECT)
            first=out/'retry-first.pdf'; first.write_bytes(engine.save())
            failed=False
            try: (out/'missing-directory'/'output.pdf').write_bytes(first.read_bytes())
            except FileNotFoundError: failed=True
            second=out/'retry-second.pdf'; second.write_bytes(engine.save())
            check('T16','native-only','real missing-directory write failure and native full-rewrite retry; not Editor state',lambda:failed and full_rewrite(src,first) and full_rewrite(src,second) and text_gone(second,SECRET) and not payload_has(second,HISTORY) and text_has(second,KEEP))
        run_case('native-retry',native_retry)
        for id,purpose in [('T17','same production Editor retry'),('T18','real Chromium WASM load')]:
            results.append({'id':id,'category':'wasm-only','purpose':purpose,'status':'NOT_RUN','detail':'native engine is not the production JavaScript Editor'})
    return results


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--mode',choices=['native','wasm'],required=True); ap.add_argument('--repo',type=Path,default=ROOT.parent.parent); ap.add_argument('--out',type=Path,required=True); ap.add_argument('--chromium',default=None); a=ap.parse_args()
    out=a.out.resolve(); out.mkdir(parents=True,exist_ok=True)
    if any(out.iterdir()): ap.error('--out must be an empty or nonexistent directory (no stale artifacts)')
    inp=out/'inputs'; exports=out/'outputs'; exports.mkdir()
    report={'mode':a.mode,'native_mupdf':fitz.VersionFitz,'pymupdf':fitz.VersionBind,'python':sys.version.split()[0],'poppler':subprocess.run(['pdftotext','-v'],capture_output=True,text=True).stderr.splitlines()[0],'fixtures':generate(inp),'results':[]}
    engine=None
    try:
        if a.mode=='native': engine=Native(exports)
        else: engine=Browser(a.repo.resolve(),out,a.chromium)
        report['results']=exercise(engine,inp,exports)
        if a.mode=='wasm': report['wasm_responses']=engine.wasm_responses; report['browser_errors']=engine.errors; report['provenance']=engine.provenance
    except Exception as e:
        report['blocker']=f'{type(e).__name__}: {e}'
        report['results']=[{'id':f'T{i:02d}','category':'execution','status':'NOT_RUN','purpose':'see test source','detail':report['blocker']} for i in range(1,19)]
    finally:
        if engine: engine.close()
    present={x['id'] for x in report['results']}
    for i in range(1,19):
        id=f'T{i:02d}'
        if id not in present: report['results'].append({'id':id,'category':'execution','status':'NOT_RUN','purpose':'see test source','detail':'fixture execution did not reach this assertion'})
    report['outputs']={p.name:{'sha256':sha(p),'bytes':p.stat().st_size} for p in sorted(exports.glob('*.pdf'))}
    report['summary']={s:sum(x['status']==s for x in report['results']) for s in ('PASS','FAIL','ERROR','NOT_RUN')}
    (out/'report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    for row in report['results']: print(f"{row['status']:8} {row['id']} {row['purpose']} -- {row['detail']}")
    print(json.dumps(report['summary'])); print('Report:',out/'report.json')
    return 2 if 'blocker' in report else (1 if report['summary']['FAIL'] or report['summary']['ERROR'] or report['summary']['NOT_RUN'] else 0)

if __name__=='__main__': sys.exit(main())
