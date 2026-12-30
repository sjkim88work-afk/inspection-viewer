"""검사기준서 프로그램. 서버나 통신 포트를 쓰지 않는다.

화면은 프로그램 창 안에서만 쓰는 app:// 주소로 띄우고, 화면의 요청은 core.py를 직접 호출해 처리한다.
데이터 폴더를 정하는 순서: --data → 프로그램 옆 '연결폴더.txt' → 프로그램 옆 데이터 폴더 → 지난번에 연결한 폴더
"""
import argparse
import json
import re
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl

import shiboken6
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QMarginsF, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPageLayout, QPageSize
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWebEngineCore import (QWebEnginePage, QWebEngineProfile, QWebEngineUrlRequestJob, QWebEngineUrlScheme,
                                     QWebEngineUrlSchemeHandler)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMainWindow, QMessageBox

import db
from core import VERSION, create_app

TITLE = "수입검사기준서"
HOME_URL = QUrl("app://local/")
HERE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent


class Core:
    """core.py를 함수처럼 호출한다. 로그인 상태는 프로그램이 켜져 있는 동안만 메모리에 둔다."""

    def __init__(self, app):
        self.app, self.cookies, self.lock = app, {}, threading.Lock()

    def call(self, method, url, headers=None, body=b""):
        with self.lock:
            cookie = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        h = {**(headers or {}), **({"Cookie": cookie} if cookie else {})}
        r = self.app.test_client(use_cookies=False).open(url, method=method, headers=h, data=body)
        with self.lock:
            for line in r.headers.getlist("Set-Cookie"):
                name, _, value = line.split(";", 1)[0].partition("=")
                if value:
                    self.cookies[name] = value
                else:
                    self.cookies.pop(name, None)
        return r.status_code, r.headers, r.get_data()


def read_body(job, size):
    """요청 본문을 정확한 크기로 한 번에 읽는다. 읽지 못하면 None.

    Qt 6.12의 본문 읽기는 여러 번에 나눠 읽으면(readAll 포함) 끝을 알아채지 못해 무한히 돌고 창이 멈춘다.
    """
    size = int(size) if size and size.isdigit() else 0
    if not size:
        return b""
    dev = job.requestBody()
    if not dev or not dev.open(QIODevice.OpenModeFlag.ReadOnly | QIODevice.OpenModeFlag.Unbuffered):
        return None
    body = bytes(dev.read(size))
    return body if len(body) == size else None


class Handler(QWebEngineUrlSchemeHandler):
    """창의 요청을 작업 스레드에서 처리해, 네트워크 폴더가 느려도 창이 멈추지 않게 한다."""
    finished = Signal(object, int, str, bytes)

    def __init__(self, core, window):
        super().__init__(window)
        self.core, self.window, self.pool = core, window, QThreadPool(self)
        self.pool.setMaxThreadCount(8)
        self.finished.connect(self.reply, Qt.ConnectionType.QueuedConnection)

    def requestStarted(self, job):
        url = job.requestUrl()
        path = url.path(QUrl.ComponentFormattingOption.FullyEncoded)
        if url.hasQuery():
            path += "?" + url.query(QUrl.ComponentFormattingOption.FullyEncoded)
        method = bytes(job.requestMethod()).decode()
        if path == "/native/folder":
            QTimer.singleShot(0, lambda: self.pick(job))
            return
        q = dict(parse_qsl(url.query(QUrl.ComponentFormattingOption.FullyEncoded)))  # 화면은 빈칸을 +로 보낸다
        native = {"/native/export/folder": self.window.export_folder, "/native/export/pdf": self.window.export_pdf,
                  "/native/export/open": self.window.export_open}.get(url.path())
        if native:
            def answer(error=None, **data):
                self.reply(job, 400 if error else 200, "application/json", json.dumps({"error": error} if error else data).encode())
            QTimer.singleShot(0, lambda: native(q, answer))
            return
        if path.startswith("/native/print?"):
            # 저장 위치를 고르는 동안 화면이 기다리지 않도록 먼저 답한다
            QTimer.singleShot(0, lambda: self.reply(job, 200, "application/json", b"{}"))
            QTimer.singleShot(50, lambda: self.window.output(q))
            return
        sent = {bytes(k).decode(): bytes(v).decode("latin-1") for k, v in job.requestHeaders().items()}
        headers = {k: v for k, v in sent.items() if k.lower() == "content-type"}
        body = b"" if method in ("GET", "HEAD") else read_body(job, {k.lower(): v for k, v in sent.items()}.get("x-body-size"))
        if body is None:
            QTimer.singleShot(0, lambda: self.reply(job, 400, "application/json", '{"error":"보낸 내용을 읽지 못했습니다. 다시 시도하세요."}'.encode()))
            return

        def work():
            try:
                excel = path == "/native/export/excel"
                status, h, data = self.core.call(method, "/api/export" if excel else path, headers, body)
                if excel and status == 200:
                    status, h, data = self.window.export_excel(data)
                kind = h.get("Content-Type", "application/octet-stream")
            except Exception as e:
                print(repr(e), file=sys.stderr) if sys.stderr else None
                status, kind, data = 500, "application/json", '{"error":"처리 중 오류가 발생했습니다."}'.encode()
            try:
                self.finished.emit(job, status, kind, data)
            except RuntimeError:
                pass  # 창이 이미 닫힘
        self.pool.start(work)

    def pick(self, job):
        path = QFileDialog.getExistingDirectory(self.window, "검사기준서 데이터를 둘 네트워크 폴더 선택")
        self.reply(job, 200, "application/json", json.dumps({"path": path}).encode())

    def reply(self, job, status, kind, data):
        if not shiboken6.isValid(job):
            return  # 화면이 바뀌어 요청이 취소됨
        if status >= 400 and not kind.startswith("application/json"):
            job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            return
        if status >= 400:  # app:// 응답에는 상태 코드가 없어 본문에 함께 넣는다
            data = json.dumps({"error": "처리하지 못했습니다.", **json.loads(data), "status": status}).encode()
        buf = QBuffer(job)
        buf.setData(QByteArray(data))
        buf.open(QIODevice.OpenModeFlag.ReadOnly)
        job.reply(QByteArray(kind.encode()), buf)


class Page(QWebEnginePage):
    def __init__(self, profile, window):
        super().__init__(profile, window)
        self.window = window

    def acceptNavigationRequest(self, url, kind, main_frame):
        if url.scheme() != "app":
            return False
        if url.path().startswith(("/files/", "/numbered/")):
            QTimer.singleShot(0, lambda: self.window.save_file(url.path()))
            return False
        return True

    def javaScriptConfirm(self, origin, text):
        return QMessageBox.question(self.window, TITLE, text) == QMessageBox.StandardButton.Yes

    def javaScriptAlert(self, origin, text):
        QMessageBox.information(self.window, TITLE, text)


class Window(QMainWindow):
    def __init__(self, core):
        super().__init__()
        self.core, self.closing, self.printer = core, False, None
        self.export_to, self.exporting = None, {}  # 한꺼번에 내보내는 폴더, 저장 중인 PDF와 끝나면 부를 함수
        self.setWindowTitle(f"{TITLE} {VERSION}")
        self.resize(1400, 900)
        self.profile = QWebEngineProfile(self)  # 이름이 없으면 디스크에 아무것도 남기지 않는다
        self.handler = Handler(core, self)
        self.profile.installUrlSchemeHandler(b"app", self.handler)
        self.view = QWebEngineView(self)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.page = Page(self.profile, self)
        self.view.setPage(self.page)
        self.page.pdfPrintingFinished.connect(self.pdf_done)
        self.view.printFinished.connect(self.print_done)
        self.setCentralWidget(self.view)
        self.view.load(HOME_URL)

    def output(self, q):
        """화면이 준비한 출력용 문서를 PDF로 저장하거나 프린터로 보낸다."""
        layout = page_layout(q.get("paper"), q.get("orient"))
        if q.get("to") == "pdf":
            name = safe_name(q.get("name"))
            target, _ = QFileDialog.getSaveFileName(self, "PDF로 저장", str(Path.home() / f"{name}.pdf"), "PDF (*.pdf)")
            if target:
                self.page.printToPdf(target, layout)
            return
        if self.printer:
            return
        self.printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        self.printer.setPageLayout(layout)
        if QPrintDialog(self.printer, self).exec() == QDialog.DialogCode.Accepted:
            self.view.print(self.printer)
        else:
            self.printer = None

    # ── 한꺼번에 내보내기 ──
    def export_folder(self, q, answer):
        """고른 위치에 새 폴더를 만든다. 항상 새 폴더라서 있던 파일을 덮어쓰지 않는다."""
        path = QFileDialog.getExistingDirectory(self, "내보낼 위치 선택", str(Path.home()))
        if not path:
            return answer(path="")
        if db.FOLDER in Path(path).parts:
            return answer(f"'{db.FOLDER}' 안에는 내보낼 수 없습니다. 다른 위치를 선택하세요.")
        self.export_to = Path(path) / f"{TITLE}_{datetime.now():%Y%m%d_%H%M%S}"
        try:
            self.export_to.mkdir()
        except OSError:
            return answer("이 위치에 폴더를 만들지 못했습니다. 저장할 수 있는 다른 위치를 선택하세요.")
        answer(path=str(self.export_to))

    def export_excel(self, data):
        """작업 스레드에서 부른다. 화면에 보낼 (상태, 머리글, 내용)을 돌려준다."""
        kind = {"Content-Type": "application/json"}
        try:
            (self.export_to / f"{TITLE}.xlsx").write_bytes(data)
        except OSError:
            return 400, kind, '{"error":"엑셀 파일을 저장하지 못했습니다. 저장 공간과 폴더 권한을 확인하세요."}'.encode()
        return 200, kind, b"{}"

    def export_pdf(self, q, answer):
        """화면이 준비한 출력용 문서를 '품명' 폴더에 저장하고, 다 쓰인 뒤에 답한다."""
        folder, name = self.export_to / safe_name(q.get("folder")), safe_name(q.get("name"))
        try:
            folder.mkdir(exist_ok=True)
        except OSError:
            return answer("폴더를 만들지 못했습니다.")
        target, n = folder / f"{name}.pdf", 1
        while target.exists():
            n += 1
            target = folder / f"{name} ({n}).pdf"
        self.exporting[target] = answer
        self.page.printToPdf(str(target), page_layout(q.get("paper"), q.get("orient")))

    def export_open(self, q, answer):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.export_to)))
        answer()

    def pdf_done(self, path, ok):
        answer = self.exporting.pop(Path(path), None)
        if answer:
            answer(None if ok else "PDF를 저장하지 못했습니다. 저장 공간과 폴더 권한을 확인하세요.")
            return
        if ok:
            self.page.runJavaScript("toast('PDF를 저장했습니다')")
        else:
            QMessageBox.warning(self, TITLE, f"PDF를 저장하지 못했습니다. 같은 이름의 파일이 열려 있으면 닫고 다시 하세요.\n{path}")

    def print_done(self, ok):
        self.printer = None
        if not ok:
            QMessageBox.warning(self, TITLE, "인쇄하지 못했습니다. 프린터를 확인하세요.")

    def save_file(self, path):
        status, headers, data = self.core.call("GET", path)
        if status != 200:
            QMessageBox.warning(self, TITLE, json.loads(data).get("error", "저장하지 못했습니다.") if status != 404 else "원본 파일이 없습니다.")
            return
        _, opts = _disposition(headers.get("Content-Disposition", ""))
        target, _ = QFileDialog.getSaveFileName(self, "도면 저장", str(Path.home() / opts.get("filename", "도면")))
        if target:
            try:
                Path(target).write_bytes(data)
            except OSError as e:
                QMessageBox.warning(self, TITLE, f"저장하지 못했습니다.\n{e}")

    def closeEvent(self, e):
        if self.closing:
            self.handler.pool.waitForDone(3000)
            self.view.setPage(None)
            shiboken6.delete(self.page)  # 프로필보다 먼저 정리해야 한다
            e.accept()
            return
        e.ignore()
        self.page.runJavaScript("dirty", self.confirm_close)
        QTimer.singleShot(2000, lambda: None if self.asked else self.confirm_close(False))

    asked = False

    def confirm_close(self, dirty):
        if self.asked:
            return
        self.asked = True
        if dirty and QMessageBox.question(self, TITLE, "저장하지 않은 번호 위치가 있습니다. 저장하지 않고 끝낼까요?") != QMessageBox.StandardButton.Yes:
            self.asked = False
            return
        self.closing = True
        self.close()


def safe_name(name):
    """Windows에서도 쓸 수 있는 파일·폴더 이름. 경로가 너무 길어지지 않게 줄인다."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name or TITLE)[:80].strip(" .") or "_"
    return "_" + name if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name) else name


def page_layout(paper, orient):
    size = QPageSize(QPageSize.PageSizeId.A3 if paper == "A3" else QPageSize.PageSizeId.A4)
    way = QPageLayout.Orientation.Landscape if orient == "landscape" else QPageLayout.Orientation.Portrait
    return QPageLayout(size, way, QMarginsF(10, 10, 10, 12), QPageLayout.Unit.Millimeter)


def _disposition(value):
    from werkzeug.http import parse_options_header
    return parse_options_header(value)


def beside():
    txt = HERE / "연결폴더.txt"
    if txt.is_file():
        line = txt.read_text(encoding="utf-8-sig").strip().strip('"')
        if line:
            return Path(line)
    return db.find(HERE)


def register_scheme():
    s = QWebEngineUrlScheme(b"app")
    s.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    F = QWebEngineUrlScheme.Flag
    s.setFlags(F.SecureScheme | F.LocalAccessAllowed | F.CorsEnabled | F.FetchApiAllowed)
    QWebEngineUrlScheme.registerScheme(s)


def reset_admin(folder, home):
    root = folder and db.find(Path(folder))
    if not root:
        QMessageBox.warning(None, TITLE, "데이터 폴더를 찾을 수 없습니다.")
        return
    if QMessageBox.question(None, TITLE, f"{root}\n\n모든 관리자 계정을 지우고 새로 만들까요?\n다른 계정과 데이터는 그대로 둡니다.") == QMessageBox.StandardButton.Yes:
        db.Store(root, home).reset_admin()


def self_check(window):
    """화면이 뜨고 처리부와 연결되는지 확인하고 끝낸다. 결과는 종료 코드로 알린다."""
    def look():
        window.page.runJavaScript(f"document.querySelector('#ver').textContent === {json.dumps(VERSION)} && " + "!!document.querySelector('.gate') && 'connected' in me && ['로그인이 필요합니다.', me.connected || me.path ? '' : '네트워크 폴더에 연결할 수 없습니다. 사내망 연결과 폴더 접근 권한을 확인하세요.'].includes(window.checked)",
                                  lambda ok: QApplication.exit(0 if ok else 1))
    # 로그인 전 요청이 거부되고 그 이유가 화면까지 오는지도 함께 본다
    QTimer.singleShot(3000, lambda: window.page.runJavaScript("api('/api/parts').catch(e => window.checked = e.message); 0"))
    QTimer.singleShot(6000, look)


def main():
    a = argparse.ArgumentParser(description=TITLE)
    a.add_argument("--demo", action="store_true", help="예시 데이터로 실행")
    a.add_argument("--data", type=Path, help="데이터 폴더")
    a.add_argument("--home", type=Path, default=Path.home() / ".inspection-viewer", help="이 PC의 설정·사본 폴더")
    a.add_argument("--reset-admin", action="store_true", help="관리자 계정을 지우고 다시 만들기")
    a.add_argument("--check", action="store_true", help="실행되는지만 확인하고 종료")
    o = a.parse_args()

    register_scheme()
    qt = QApplication(sys.argv[:1])
    qt.setApplicationName(TITLE)
    with tempfile.TemporaryDirectory(prefix="inspection-demo-", ignore_cleanup_errors=True) as tmp:
        if o.demo:
            from demo import seed
            home, share = Path(tmp) / "home", Path(tmp) / "share"
            share.mkdir()
            store = db.Store.create(share, home)
            app = create_app(home, store.root, demo=True)
            seed(app, store)
        else:
            folder = o.data or beside()
            if o.reset_admin:
                conf = o.home / "config.json"
                if not folder and conf.is_file():
                    folder = json.loads(conf.read_text(encoding="utf-8")).get("folder")
                reset_admin(folder, o.home)
            app = create_app(o.home, folder)
        window = Window(Core(app))
        window.show()
        if o.check:
            self_check(window)
        code = qt.exec()
        if shiboken6.isValid(window.page):
            shiboken6.delete(window.page)
    return code


if __name__ == "__main__":
    sys.exit(main())
