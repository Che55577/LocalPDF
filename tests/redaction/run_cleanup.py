#!/usr/bin/env python3
"""Independent explicit cleanup + shared image verification. Uses real WASM, no mocks."""
import argparse
import json
from pathlib import Path
import sys
import traceback
import fitz
from run import (Browser, generate, SECRET, KEEP, ATTACH, META, XMP, HISTORY,
                 SCAN_RECT, text_has, text_gone, payload_has, full_rewrite,
                 pixel, red, black, green, embedded_red_pixels, sha)

ANNOT_SECRET = "ANNOT_EMBED_SECRET_87D"
AF_SECRET = "ASSOCIATED_FILE_SECRET_31B"
PAGE_XMP = "PAGE_XMP_SECRET_4EF"
ODD_SECRET = "ODD_EMBEDDED_FILE_SECRET_591"
ATTACH_MARKERS = (ATTACH, ANNOT_SECRET, AF_SECRET)
META_MARKERS = (META, XMP, PAGE_XMP)


def add_stream(doc, typ, body):
    xref = doc.get_new_xref()
    doc.update_object(xref, f"<< /Type /{typ} >>")
    doc.update_stream(xref, body, compress=False)
    return xref


def composite(folder):
    path=folder/'combined.pdf'
    with fitz.open(folder/'metadata.pdf') as d:
        p=d[0]
        d.embfile_add('private.txt', ATTACH.encode(), filename='private.txt')
        p.add_file_annot((300, 250), ANNOT_SECRET.encode(), 'annotation.bin')
        ef=add_stream(d, 'EmbeddedFile', AF_SECRET.encode())
        fs=d.get_new_xref()
        d.update_object(fs, f"<< /Type /Filespec /F (associated.bin) /AFRelationship /Data /EF << /F {ef} 0 R >> >>")
        d.xref_set_key(p.xref, 'AF', f'[{fs} 0 R]')
        d.xref_set_key(d.pdf_catalog(), 'AF', f'[{fs} 0 R]')
        mx=add_stream(d, 'Metadata', ('<x:xmpmeta xmlns:x="adobe:ns:meta/">'+PAGE_XMP+'</x:xmpmeta>').encode())
        d.xref_set_key(mx, 'Subtype', '/XML')
        d.xref_set_key(p.xref, 'Metadata', f'{mx} 0 R')
        d.save(path, garbage=0, deflate=False)
    return path


def odd_file(folder):
    path=folder/'unsupported-reference.pdf'
    with fitz.open(folder/'latin.pdf') as d:
        ef=add_stream(d, 'EmbeddedFile', ODD_SECRET.encode())
        d.xref_set_key(d.pdf_catalog(), 'PrivatePayload', f'{ef} 0 R')
        d.save(path, garbage=0, deflate=False)
    return path


def shared_image(folder):
    path=folder/'shared-image.pdf'
    with fitz.open(folder/'scan.pdf') as d:
        xref=d[0].get_images(full=True)[0][0]
        p=d.new_page(width=360,height=300)
        p.insert_image(fitz.Rect(20,30,320,230),xref=xref)
        p.insert_text((25,270),KEEP,fontsize=12)
        d.save(path,garbage=0,deflate=False)
    return path


def rendered(path):
    with fitz.open(path) as d:
        return [(p.rect, p.get_pixmap(alpha=False,annots=False).samples) for p in d]


def at(path, index, x, y):
    with fitz.open(path) as d:
        return tuple(d[index].get_pixmap(alpha=False).pixel(x,y))[:3]


def has_file_annot(path):
    with fitz.open(path) as d:
        return any(a.type[0]==fitz.PDF_ANNOT_FILE_ATTACHMENT for p in d for a in (p.annots() or []))


def attachments_absent(path):
    with fitz.open(path) as d:
        if d.embfile_names(): return False
    return not has_file_annot(path) and all(not payload_has(path,s) for s in ATTACH_MARKERS)


def metadata_absent(path):
    with fitz.open(path) as d:
        if d.xref_get_key(-1,'Info')[0] != 'null' or d.get_xml_metadata(): return False
        if any(d.xref_get_key(p.xref,'Metadata')[0]!='null' for p in d): return False
    return all(not payload_has(path,s) for s in META_MARKERS)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--repo',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    a=p.parse_args(); out=a.out.resolve(); out.mkdir(parents=True,exist_ok=True)
    if any(out.iterdir()): p.error('out must be empty')
    inputs=out/'inputs'; outputs=out/'outputs'; outputs.mkdir()
    report={'results':[], 'provenance':{},'blocker':None}
    engine=None

    def check(id, purpose, fn):
        try:
            result=bool(fn()); status='PASS' if result else 'FAIL'; detail='criterion satisfied' if result else 'criterion not satisfied'
        except Exception as e:
            status='ERROR'; detail=f'{type(e).__name__}: {e}'
        report['results'].append(dict(id=id,purpose=purpose,status=status,detail=detail))
        print(status,id,purpose,detail,flush=True)

    def do(id,purpose,fn):
        check(id,purpose,fn)

    try:
        generate(inputs)
        src=composite(inputs); odd=odd_file(inputs); shared=shared_image(inputs)
        orig_hash=sha(src)
        engine=Browser(a.repo.resolve(),out,None)
        report['provenance']=engine.provenance
        # The original harness still uses the production Editor, not the cleanup API.
        def shared_both():
            engine.open(shared)
            engine.mark(0,SCAN_RECT); engine.mark(1,SCAN_RECT)
            dst=outputs/'shared-both.pdf'; dst.write_bytes(engine.save())
            return (red(at(shared,0,70,80)) and red(at(shared,1,70,80))
                    and all(black(at(dst,i,70,80)) and green(at(dst,i,240,180)) for i in (0,1))
                    and not embedded_red_pixels(dst) and full_rewrite(shared,dst))
        do('P01','shared XObject redacted at both occurrences; green pixels preserved; original red pixels absent from all image XObjects',shared_both)

        def shared_one():
            engine.open(shared); engine.mark(0,SCAN_RECT)
            dst=outputs/'shared-one.pdf'; dst.write_bytes(engine.save())
            # Intentional negative control: another visible occurrence is not selected.
            return (black(at(dst,0,70,80)) and green(at(dst,0,240,180))
                    and red(at(dst,1,70,80)) and embedded_red_pixels(dst))
        do('P02','unselected second occurrence remains visible; page redaction is not global image sanitization',shared_one)

        def cleanup_page():
            engine.page.goto(engine.url+'/tests/redaction/cleanup-harness.html')
            engine.page.wait_for_function('window.cleanupHarness !== undefined',timeout=15000)
        cleanup_page()

        def clean(inp,dst,attachments,metadata):
            result=engine.page.evaluate('([bytes,opts])=>window.cleanupHarness.run(bytes,opts)',
                 [list(inp.read_bytes()),{'attachments':attachments,'metadata':metadata}])
            dst.write_bytes(bytes(result['bytes']))
            report.setdefault('removed',{})[dst.name]=result['removed']
            return dst

        check('S01','positive controls: all six fixture markers recoverable, annotation present',lambda:all(payload_has(src,s) for s in ATTACH_MARKERS+META_MARKERS) and has_file_annot(src))
        both=outputs/'both.pdf'
        check('S02','explicit both options remove named, annotation and associated attachment payloads',lambda:attachments_absent(clean(src,both,True,True)))
        check('S03','explicit metadata cleanup removes Info, document and page XMP',lambda:metadata_absent(both))
        check('S04','cleaning does not redact visible target or public text, pixel-identical page content with annotations excluded',lambda:text_has(both,SECRET) and text_has(both,KEEP) and rendered(src)==rendered(both) and sha(src)==orig_hash)
        check('S05','new export is a full rewrite, old PDF not retained',lambda:full_rewrite(src,both))
        attach=outputs/'attachments-only.pdf'
        check('S06','attachments-only removes attachments but preserves all selected-out metadata',lambda:attachments_absent(clean(src,attach,True,False)) and all(payload_has(attach,s) for s in META_MARKERS))
        meta=outputs/'metadata-only.pdf'
        check('S07','metadata-only removes metadata but preserves all selected-out attachment payloads and annotation',lambda:metadata_absent(clean(src,meta,False,True)) and all(payload_has(meta,s) for s in ATTACH_MARKERS) and has_file_annot(meta))
        again=outputs/'retry-clean.pdf'
        def retry():
            failed=False
            try: (out/'missing'/'out.pdf').write_bytes(both.read_bytes())
            except FileNotFoundError: failed=True
            clean(src,again,True,True)
            return failed and full_rewrite(src,again) and attachments_absent(again) and metadata_absent(again) and sha(src)==orig_hash
        check('S08','actual filesystem write failure, retry from unchanged original removes all selected data',retry)
        def reject(inp,opts,message):
            try:
                engine.page.evaluate('([bytes,opts])=>window.cleanupHarness.run(bytes,opts)',[list(inp.read_bytes()),opts])
            except Exception as e: return message in str(e)
            return False
        check('S09','no-op option selection rejected',lambda:reject(src,{'attachments':False,'metadata':False},'Select at least one'))
        check('S10','nonstandard reachable typed payload fails closed, no successful output',lambda:payload_has(odd,ODD_SECRET) and reject(odd,{'attachments':True,'metadata':False},'Unsupported surviving'))
        hist=outputs/'history-clean.pdf'
        check('S11','metadata cleanup of incrementally updated input drops old revision marker',lambda:full_rewrite(inputs/'history.pdf',clean(inputs/'history.pdf',hist,False,True)) and not payload_has(hist,HISTORY) and text_has(hist,SECRET))
        check('S12','real pinned WASM network response observed',lambda:any(x['status']==200 for x in engine.wasm_responses))
        report['wasm_responses']=engine.wasm_responses
        report['browser_errors']=engine.errors
    except Exception as e:
        report['blocker']=f'{type(e).__name__}: {e}'
        traceback.print_exc()
    finally:
        if engine: engine.close()
        done={x['id'] for x in report['results']}
        for id in ['P01','P02']+[f'S{i:02d}' for i in range(1,13)]:
            if id not in done: report['results'].append(dict(id=id,purpose='see source',status='NOT_RUN',detail=report['blocker'] or 'not reached'))
        report['summary']={s:sum(x['status']==s for x in report['results']) for s in ('PASS','FAIL','ERROR','NOT_RUN')}
        report['inputs']={p.name:sha(p) for p in sorted(inputs.glob('*.pdf'))}
        report['outputs']={p.name:sha(p) for p in sorted(outputs.glob('*.pdf'))}
        (out/'report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n')
        print('EXTENDED SUMMARY',json.dumps(report['summary']),flush=True)
        if report['blocker']: print('BLOCKER',report['blocker'],flush=True)
    return 0 if report['summary']['PASS']==14 and not report['blocker'] else 1

if __name__=='__main__': sys.exit(main())
