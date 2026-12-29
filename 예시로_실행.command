#!/bin/bash
# 가상환경은 OneDrive 동기화를 피해 홈 폴더에 만든다
cd "$(dirname "$0")" || exit 1
V="$HOME/.inspection-viewer-venv"
export PYTHONDONTWRITEBYTECODE=1
[ -x "$V/bin/python" ] || python3 -m venv "$V" || exit 1
"$V/bin/python" -c "import flask,pypdfium2,PIL,PySide6.QtWebEngineCore" 2>/dev/null || "$V/bin/python" -m pip install -r requirements.txt || exit 1
exec "$V/bin/python" run.py --demo "$@"
