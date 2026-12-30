"""실제 프로그램 창에서 엑셀·PDF 한꺼번에 내보내기를 확인한다. 사용: python tests/export_window.py [결과를 남길 폴더]"""
import faulthandler
import os
import sys
import tempfile
from pathlib import Path

faulthandler.dump_traceback_later(80, exit=True)
sys.path.insert(0, str(Path(__file__).parents[1]))
import pypdfium2 as pdfium
from openpyxl import load_workbook
from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog

import db
import run
from core import create_app
from demo import seed

run.register_scheme()
qt = QApplication(["export"])
out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp())
tmp = Path(tempfile.mkdtemp()); (tmp / "net").mkdir()
store = db.Store.create(tmp / "net", tmp / "pc"); app = create_app(tmp / "pc", store.root); seed(app, store)
w = run.Window(run.Core(app)); w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents); w.resize(1300, 850); w.show()


def wait(ms):
    loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()


def js(code, until="true", limit=20000):
    w.page.runJavaScript(code + ";0")
    for _ in range(limit // 100):
        wait(100); got = []
        w.page.runJavaScript(f"!!({until})", got.append); wait(50)
        if got and got[0]:
            return
    w.grab().save(str(out / "stuck.png"))
    raise SystemExit(f"기다렸지만 되지 않음: {until}")


def export(where, until, before=""):
    dest = tmp / where; dest.mkdir(exist_ok=True)
    QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: str(dest))
    js("document.querySelector('#exp').click()", "dlg.open && dlg.querySelector('[name=excel]')")
    if before == "":
        w.grab().save(str(out / "dialog.png"))
    js(f"{before};dlg.querySelector('button.main').click()", until)
    made = [p for p in dest.iterdir() if p.is_dir()]
    return made[0] if made else None


DONE = "dlg.open && dlg.innerText.includes('내보내기를 마쳤습니다')"
js("0", "document.querySelector('.gate')")
js("(async()=>{await api('/api/setup','POST',{login:'admin',name:'관리자',password:'t-'+crypto.randomUUID()});await start()})()", "document.querySelectorAll('.list a').length === 2")
# 파일 이름에 쓸 수 없는 글자, 정리하면 이름이 같아지는 품번, 도면 없는 기준서도 넣는다
js("(async()=>{for(const n of ['A/1','A:1'])await api('/api/parts','POST',{part_no:n,name:'브라켓+ <좌>',car_model:'예시차종B'});await list()})()", "listed.length === 4")
top = export("all", DONE)
w.grab().save(str(out / "done.png"))
files = sorted(p.relative_to(top).as_posix() for p in top.rglob("*") if p.is_file())
print("\n".join(files), flush=True)
assert files == sorted(["수입검사기준서.xlsx", "브라켓+ _좌_/수입검사기준서_A_1_예시차종B.pdf", "브라켓+ _좌_/수입검사기준서_A_1_예시차종B (2).pdf",
                        "압축 스프링/수입검사기준서_SAMPLE-10001_예시차종A 외 1_개정00.pdf", "압축 스프링/수입검사기준서_SAMPLE-10002_예시차종B_개정00.pdf"]), files
assert load_workbook(top / "수입검사기준서.xlsx")["기준서 목록"].max_row == 5
for no in ("SAMPLE-10001", "SAMPLE-10002"):
    pdf = pdfium.PdfDocument(top / next(x for x in files if no in x))
    text = "".join("".join(p.get_textpage().get_text_range().split()) for p in pdf)
    other = {"SAMPLE-10001": "SAMPLE-10002", "SAMPLE-10002": "SAMPLE-10001"}[no]
    assert no in text and other not in text and "한꺼번에" not in text, no
    assert sum(1 for p in pdf for o in p.get_objects() if o.type == 3) >= 1, "도면이 없음"
js("dlg.close()")
# 고른 차종만, 엑셀만
js("(()=>{const s=document.querySelector('#car');s.value='예시차종A';s.onchange({target:s})})()", "listed.length === 1")
top = export("one", DONE, "dlg.querySelector('[name=pdf]').checked=false")
assert [p.name for p in top.rglob("*")] == ["수입검사기준서.xlsx"] and load_workbook(top / "수입검사기준서.xlsx")["기준서 목록"].max_row == 2
js("dlg.close()")
# 데이터 폴더 안에는 내보내지 않는다
before = sorted(store.root.iterdir())
export(store.root / "backup", "dlg.querySelector('.err').innerText.includes('안에는 내보낼 수 없습니다')", "0")
assert sorted(store.root.iterdir()) == before and not any(p.is_dir() for p in (store.root / "backup").iterdir())
js("dlg.close()")
# 한 개가 실패해도 나머지는 저장하고 무엇이 빠졌는지 알린다. 중지하면 거기서 끝난다
js("(()=>{const s=document.querySelector('#car');s.value='';s.onchange({target:s})})()", "listed.length === 4")
top = export("bad", "dlg.open && dlg.innerText.includes('저장하지 못한 PDF 1개')", "window.keep=api;api=(u,...a)=>u==='/api/parts/2'?Promise.reject(Error('시험 오류')):keep(u,...a)")
assert len(list(top.rglob("*.pdf"))) == 3
js("api=keep;dlg.close()")
top = export("stop", "dlg.open && dlg.innerText.includes('중지했습니다')", "api=(u,...a)=>{if(u.startsWith('/native/export/pdf'))dlg.querySelector('[data-x]').click();return keep(u,...a)}")
assert len(list(top.rglob("*.pdf"))) == 1
print("한꺼번에 내보내기 정상", flush=True)
os._exit(0)
