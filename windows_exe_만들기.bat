@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONDONTWRITEBYTECODE=1
set PYTHONUTF8=1
set "B=%LOCALAPPDATA%\inspection-viewer-build"
if not exist "%B%\venv\Scripts\python.exe" py -3 -m venv "%B%\venv"
"%B%\venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller || goto fail
"%B%\venv\Scripts\python.exe" build.py "%B%" || goto fail
echo.
echo 완료: 배포 폴더의 검사기준서.zip 을 확인하세요.
pause
exit /b 0
:fail
echo.
echo 만들지 못했습니다. 위 오류 내용을 확인하세요.
pause
exit /b 1
