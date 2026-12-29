"""현재 운영체제용 프로그램을 만든다: python build.py <작업 폴더>. Windows용은 Windows에서 만들어야 한다."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import PyInstaller.__main__

here, work = Path(__file__).resolve().parent, Path(sys.argv[1]).resolve()
PyInstaller.__main__.run([
    str(here / "run.py"), "--onedir", "--windowed", "--noconfirm", "--name", "InspectionViewer",
    "--add-data", f"{here / 'static'}{os.pathsep}static", "--collect-all", "pypdfium2", "--collect-all", "pypdfium2_raw",
    "--distpath", str(work / "dist"), "--workpath", str(work / "build"), "--specpath", str(work)])
win = sys.platform == "win32"
exe = work / "dist" / ("InspectionViewer/InspectionViewer.exe" if win else "InspectionViewer.app/Contents/MacOS/InspectionViewer")
print("실행 확인 중...", flush=True)
subprocess.run([str(exe), "--demo", "--check"], check=True, timeout=120)
out = work / "검사기준서_배포"
if win:
    shutil.copy2(here / "사용법.md", work / "dist" / "InspectionViewer" / "사용법.txt")
print("완성:", shutil.make_archive(str(out), "zip", work / "dist", "InspectionViewer") if win else exe.parents[2])
if win:
    (here / "배포").mkdir(exist_ok=True)
    shutil.copy2(f"{out}.zip", here / "배포" / "검사기준서.zip")
