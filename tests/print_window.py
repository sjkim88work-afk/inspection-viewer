"""실제 프로그램 창에서 A4/A3 PDF 출력을 확인한다. 사용: python tests/print_window.py [PDF를 남길 폴더]"""
import faulthandler
import os
import sys
import tempfile
from pathlib import Path

faulthandler.dump_traceback_later(90, exit=True)
sys.path.insert(0, str(Path(__file__).parents[1]))
import pypdfium2 as pdfium
from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog

import db
import run
from core import create_app
from demo import seed

run.register_scheme()
qt = QApplication(["print"])
out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp())
tmp = Path(tempfile.mkdtemp()); (tmp / "net").mkdir()
store = db.Store.create(tmp / "net", tmp / "pc"); app = create_app(tmp / "pc", store.root); seed(app, store)
core = run.Core(app)
w = run.Window(core); w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents); w.resize(1300, 850); w.show()


def wait(ms):
    loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()


def words(pdf):
    """PDF의 글자. 쪽에 따라 글자마다 줄바꿈이 섞여 읽히므로 빈칸을 모두 없앤다."""
    return "".join("".join(p.get_textpage().get_text_range().split()) for p in pdf)


def js(code, until="true", limit=15000):
    """코드를 실행하고 until이 참이 될 때까지 기다린다."""
    w.page.runJavaScript(code + ";0")
    for _ in range(limit // 100):
        wait(100); got = []
        w.page.runJavaScript(f"!!({until})", got.append)
        wait(50)
        if got and got[0]:
            return
    raise SystemExit(f"기다렸지만 되지 않음: {until}")


js("0", "document.querySelector('.gate')")
js("(async()=>{await api('/api/setup','POST',{login:'admin',name:'관리자',password:'t-'+crypto.randomUUID()});await start();location.hash='#/settings'})()", "document.querySelector('#ss')")
w.grab().save(str(out / "settings.png"))
# 서명을 마우스로 쓰는 것과 같은 순서로 그린다
js("document.querySelector('#ss').click()", "document.querySelector('#pad')")
js("""(()=>{const c=document.querySelector('#pad'),r=c.getBoundingClientRect();c.setPointerCapture=()=>{};
const e=(t,x,y)=>c.dispatchEvent(new PointerEvent(t,{clientX:r.left+x*r.width,clientY:r.top+y*r.height,pointerId:1}));
e('pointerdown',.3,.6);for(let i=0;i<60;i++)e('pointermove',.3+i*.007,.5+Math.sin(i/4)*.25);e('pointerup',.7,.5)})()""")
w.grab().save(str(out / "pad.png"))
js("document.querySelector('#dlg button.main').click()", "!dlg.open && document.querySelector('.logobox img')")
js("window.confirm=()=>true;location.hash='#/part/1'", "document.querySelector('[data-sign]')")
js("document.querySelector('[data-sign]').click()", "document.querySelector('.signs img')?.complete")
w.grab().save(str(out / "part.png"))
# 차종으로 거르고, 기준서를 나눴다가 다시 합친다
js("(()=>{const s=document.querySelector('#car');s.value='예시차종B';s.onchange({target:s})})()", "document.querySelectorAll('.list a').length === 1 && document.querySelector('.list a').innerText.includes('SAMPLE-10002')")
js("(()=>{const s=document.querySelector('#car');s.value='';s.onchange({target:s})})()", "document.querySelectorAll('.list a').length === 2")
js("document.querySelector('.list summary').click()", "!document.querySelector('.list details').open")
js("list()", "!document.querySelector('.list details').open")
js("document.querySelector('.list summary').click()", "document.querySelector('.list details').open")
js("document.querySelector('#sp').click()", "dlg.open")
js("dlg.querySelector('[value=예시차종C]').checked=true;dlg.querySelector('button.main').click()", "!dlg.open && location.hash==='#/part/3' && document.querySelectorAll('.list a').length === 3 && document.querySelector('.doc h1').innerText.includes('예시차종C')")
js("document.querySelector('#merge').click()", "dlg.open")
w.grab().save(str(out / "merge.png"))
js("dlg.querySelector('[name=pick]').click();dlg.querySelector('button.main').click()", "!dlg.open && document.querySelectorAll('.list a').length === 2")
js("location.hash='#/part/1'", "document.querySelector('.doc h1').innerText.includes('예시차종A, 예시차종C') && document.querySelector('[data-sign][data-on]')")
js("document.querySelector('[data-sign][data-on]').click()", "document.querySelector('.signs img')?.complete")
w.grab().save(str(out / "tree.png"))
# 화면에서 규격과 밀시트 기준을 고쳐 저장한다
js("document.querySelector('#ei').click()", "dlg.open")
w.grab().save(str(out / "edit.png"))
js("(()=>{dlg.querySelector('[data-more=\"1\"]').click();const t=dlg.querySelector('tbody[data-major=\"1\"] tr:last-child');t.querySelector('[name=minor]').value='표시';t.querySelector('[name=name]').value='라벨';dlg.querySelector('[name=reason]').value='시험';dlg.querySelector('button.main').click()})()", "!dlg.open && document.querySelector('.spec').innerText.includes('외관-3')")
js("location.hash='#/materials'", "document.querySelector('[data-m]')")
w.grab().save(str(out / "materials.png"))
js("document.querySelector('[data-m]').click()", "dlg.open")
w.grab().save(str(out / "material.png"))
js("(()=>{dlg.querySelector('[name=upper]').value='3';dlg.querySelector('[name=reason]').value='시험';dlg.querySelector('button.main').click()})()", "!dlg.open && document.querySelector('.mat .n + .n').innerText === '3'")
js("location.hash='#/part/1'", "document.querySelector('[data-sign][data-on]')")
js("document.querySelector('[data-sign][data-on]').click()", "document.querySelector('.signs img')?.complete")
SIZES = {("A4", "portrait"): (210, 297), ("A4", "landscape"): (297, 210), ("A3", "portrait"): (297, 420), ("A3", "landscape"): (420, 297)}
for (paper, orient), mm in SIZES.items():
    target = out / f"{paper}-{orient}.pdf"
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(target), ""))
    done = []; w.page.pdfPrintingFinished.connect(lambda p, ok: done.append(ok))
    js("document.querySelector('#pr').click()", "dlg.open")
    if (paper, orient) == ("A4", "portrait"):
        w.grab().save(str(out / "dialog.png"))
    js(f"document.querySelector('[name=page]').value='{paper}-{orient}';document.querySelector('#dlg button.main').click()", "!dlg.open")
    for _ in range(100):
        if done:
            break
        wait(100)
    assert done and done[0], f"{paper} {orient} 저장 실패"
    pdf = pdfium.PdfDocument(target)
    got = tuple(round(v / 72 * 25.4) for v in pdf[0].get_size())
    text = words(pdf)
    images = sum(1 for p in pdf for o in p.get_objects() if o.type == 3)
    print(paper, orient, "크기", got, "쪽수", len(pdf), "그림", images, flush=True)
    assert got == mm, got
    for word in ("SAMPLE-10001", "압축", "작성", "검토", "승인", "관리자", "하중", "DIM'S", "외관-2", "한도견본과", "재질-1", "예시재질", "인장강도", "수입검사기준서", "협력사", "당사", "○"):
        assert word in text, f"{word} 없음"
    assert f"1/{len(pdf)}" in text and "최신개정" in text, "아래쪽 문구나 쪽 번호가 없음"
    assert images >= 2, "도면이나 서명이 없음"
# 항목이 많으면 여러 쪽으로 이어지고 빠지는 줄이 없어야 한다
js("(async()=>{const p=await api('/api/parts/2');await api('/api/parts/2/items','PUT',{version:p.version,reason:'시험',std_rev:'01',items:Array.from({length:60},(_,i)=>({no:i+1,name:'항목'+(i+1)+'끝',spec:'10',criteria:'긴 판정기준 문장을 넣어 줄이 바뀌는지 봅니다'}))});location.hash='#/part/2'})()", "document.querySelectorAll('.spec tr[data-no]').length === 60")
for paper, orient in SIZES:
    target = out / f"long-{paper}-{orient}.pdf"; done.clear()
    js("document.querySelector('#pr').click()", "dlg.open")
    js(f"document.querySelector('[name=page]').value='{paper}-{orient}';document.querySelector('[name=hist]').checked=true;document.querySelector('#dlg button.main').click()", "!dlg.open")
    for _ in range(100):
        if done:
            break
        wait(100)
    pdf = pdfium.PdfDocument(target)
    text = words(pdf)
    lost = [i for i in range(1, 61) if f"항목{i}끝" not in text]
    print("60항목", paper, orient, len(pdf), "쪽", flush=True)
    assert done and done[0] and not lost and "개정이력" in text, (paper, orient, lost)
print("PDF 출력 정상", flush=True)
os._exit(0)
