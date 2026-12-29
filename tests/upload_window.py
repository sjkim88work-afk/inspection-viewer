"""실제 창에서 디스크의 도면을 파일 선택으로 골라 도면으로 등록해 본다: python tests/upload_window.py <쪽수> <대략 MB> [pdf|tif]
창이 멈추는지(화면 스레드가 얼마나 오래 막히는지)와 등록이 끝나는지 확인한다."""
import faulthandler
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run
import db
from core import create_app
from demo import seed
from PIL import Image
from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

PAGES, MB, LIMIT = int(sys.argv[1]), float(sys.argv[2]), 40
KIND = sys.argv[3] if len(sys.argv) > 3 else "pdf"
faulthandler.dump_traceback_later(25, exit=True)  # 완전히 멈추면 멈춘 위치를 찍고 끝낸다
t0 = time.monotonic()


def log(*a):
    print(f"{time.monotonic() - t0:6.1f}s", *a, flush=True)


def wait(ms):
    loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()


def js(w, code, tries=50):
    w.page.runJavaScript("window.__r=undefined;(async()=>{try{window.__r=JSON.stringify(await(async()=>{%s})())??'null'}catch(e){window.__r='ERR '+e.stack}})();0" % code)
    for _ in range(tries):
        out = []
        w.page.runJavaScript("window.__r", out.append)
        wait(100)
        if out and out[0]:
            return out[0]
    return "TIMEOUT"


run.register_scheme()
qt = QApplication(["t"])
tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
T = Path(tmp.name)
(T / "net").mkdir()
side = max(200, int((MB * 1e6 / PAGES / 1.5) ** .5))
im = Image.frombytes("RGB", (side, side), os.urandom(side * side * 3))
pdf = T / f"시험 도면.{KIND}"
kw = {"quality": 90, "resolution": side / 16} if KIND == "pdf" else {"compression": "group4"}
im = im if KIND == "pdf" else im.convert("1")
im.save(pdf, "PDF" if KIND == "pdf" else "TIFF", save_all=True, append_images=[im] * (PAGES - 1), **kw)
log(f"{KIND.upper()} {pdf.stat().st_size / 1e6:.1f}MB {PAGES}쪽")

store = db.Store.create(T / "net", T / "s")
app = create_app(T / "s", store.root)
seed(app, store)
w = run.Window(run.Core(app))
w.page.chooseFiles = lambda *a: [str(pdf)]
w.resize(1300, 900); w.show(); wait(3000)
log("관리자", js(w, "const f=document.querySelector('.gate form');f.login.value='admin';f.elements.name.value='a';f.new.value=f.again.value='test-'+crypto.randomUUID();f.querySelector('button.main').click();await new Promise(r=>setTimeout(r,1500));return !!me.user"))
box = js(w, """location.hash='#/drawings';await new Promise(r=>setTimeout(r,800));document.querySelector('#nd').click();
const s=(q,v)=>dlg.querySelector(q).value=v;s('[name=drawing_no]','T-1');s('[name=rev]','A');s('[data-k=part_no]','P');s('[data-k=name]','N');s('[data-k=car_model]','C');
const b=dlg.querySelector('[type=file]').getBoundingClientRect();return [b.left+40,b.top+b.height/2]""")
log("파일 칸", box)
x, y = eval(box)
QTest.mouseClick(w.view.focusProxy(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(x), int(y)))
wait(1500)
log("선택", js(w, "const f=dlg.querySelector('[type=file]').files[0];return f&&[f.name,f.size]"))

beat = {"last": time.monotonic(), "max": 0}


def tick():
    now = time.monotonic(); beat["max"] = max(beat["max"], now - beat["last"]); beat["last"] = now
    faulthandler.dump_traceback_later(10, exit=True)  # 창이 10초 굳으면 바로 끝낸다. 무한 반복은 메모리를 계속 쓴다


timer = QTimer(); timer.timeout.connect(tick); timer.start(20)
start = beat["last"] = time.monotonic()
w.page.runJavaScript("dlg.querySelector('button.main').click()")
state = "null"
while time.monotonic() - start < LIMIT:
    state = js(w, "return location.hash.startsWith('#/balloons/')||dlg.querySelector('.err')?.textContent||null")
    if state != "null":
        break
took = time.monotonic() - start
log(f"결과 {state} / 걸린 시간 {took:.1f}s / 창이 멈춘 최장 시간 {beat['max']:.2f}s")
same = big = None
if state == "true":
    rid = js(w, "return +location.hash.split('/')[2]")
    same = w.core.call("GET", f"/files/{rid}")[2] == pdf.read_bytes()
    big = js(w, "return await api('/api/login','POST',{login:'가'.repeat(100000),password:'x'}).catch(e=>e.message)")
log(f"원본과 동일 {same} / 큰 내용 요청의 응답 {big}")
ok = state == "true" and same and big and "TIMEOUT" not in big and "읽지 못" not in big and beat["max"] < 2
sys.stdout.flush()
os._exit(0 if ok else 1)
