"""검사기준서 처리부. 통신 포트를 열지 않고 run.py가 직접 호출한다. 권한: viewer(보기) < editor(등록·개정) < admin(계정 관리)."""
import functools
import hashlib
import io
import json
import math
import random
import re
import secrets
import shutil
import sqlite3
import tempfile
import time
import unicodedata
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, abort, g, jsonify, request, send_file, session
from werkzeug.security import check_password_hash, generate_password_hash

import db
import excel
from db import Conflict, NotConnected, Store
from numbered import make_pdf
from render import TYPES, render, render_picture

PART = {"part_no": "품번", "name": "품명", "car_model": "차종", "safety": "안전특성", "status": "상태", "note": "비고"}
ITEM = {"name": "항목", "kind": "구분", "spec": "규격", "lower": "하한", "upper": "상한", "method": "측정방법",
        "gauge": "측정기", "sample": "샘플수", "criteria": "판정기준"}
DIMS = "DIM'S"  # 도면 번호를 따라가는 대분류. 나머지 대분류는 checks 표에 둔다
DAILY = {"supplier": "협력사 일상점검", "own": "당사 일상점검"}
MATERIAL = {"name": "재질", "spec_no": "적용 규격", "rev": "개정", "note": "비고"}
MROW = {"grp": "분류", "name": "항목", "unit": "단위", "lower": "하한", "upper": "상한", "note": "기준"}
ROLES = {"viewer": 1, "editor": 2, "admin": 3}



def app_version():
    """build.py가 릴리스 태그로 만들어 넣은 버전. 코드를 직접 실행하면 '개발판'."""
    try:
        return (Path(__file__).parent / "version.txt").read_text(encoding="utf-8").strip() or "개발판"
    except OSError:
        return "개발판"


VERSION = app_version()


class Bad(Exception):
    def __init__(self, msg, code=400):
        self.msg, self.code = msg, code


def clean(v):
    return unicodedata.normalize("NFC", "" if v is None else str(v)).strip()


def key(v):
    return "".join(ch for ch in clean(v).casefold() if ch not in "- ._")


def cars(v):
    """쉼표로 적은 적용 차종. 빈칸과 겹치는 것은 뺀다."""
    out = {}
    for c in re.split("[,，]", clean(v)):
        if c.strip():
            out.setdefault(c.strip().casefold(), c.strip())
    return list(out.values())


def car_set(v):
    return {c.casefold() for c in cars(v)} or {""}


def body():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        raise Bad("잘못된 요청입니다.")
    return d


def rows(sql, *a):
    return [dict(r) for r in g.con.execute(sql, a)]


def one(sql, *a, missing="찾을 수 없습니다."):
    r = g.con.execute(sql, a).fetchone()
    if r is None:
        raise Bad(missing, 404)
    return dict(r)


def ref(table, v, label):
    if v in (None, ""):
        return None
    r = g.con.execute(f"SELECT id FROM {table} WHERE id=?", (v,)).fetchone()
    if not r:
        raise Bad(f"{label}을(를) 찾을 수 없습니다.")
    return r["id"]


def number(v, label):
    v = clean(v)
    if v:
        try:
            ok = math.isfinite(float(v))
        except ValueError:
            ok = False
        if not ok:
            raise Bad(f"{label}은 숫자만 입력하세요: {v}")
    return v


def positive(v, label):
    if isinstance(v, bool) or not str(v).isascii() or not str(v).isdigit() or not 1 <= int(v) <= 999:
        raise Bad(f"{label}는 1~999 사이의 숫자여야 합니다.")
    return int(v)


def parse_items(raw):
    if not isinstance(raw, list) or not all(isinstance(i, dict) for i in raw):
        raise Bad("잘못된 요청입니다.")
    out = {}
    for r in raw:
        no = positive(r.get("no"), "번호")
        if no in out:
            raise Bad(f"{no}번이 두 번 있습니다.")
        it = {k: clean(r.get(k)) for k in ITEM}
        if not it["name"]:
            raise Bad(f"{no}번의 검사 항목 이름이 비어 있습니다.")
        limits(it, f"{no}번")
        m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*~\s*(-?\d+(?:\.\d+)?)", it["spec"])
        if m and any(it[k] and float(it[k]) != float(s) for k, s in zip(("lower", "upper"), m.groups())):
            raise Bad(f"{no}번의 규격({it['spec']})과 하한·상한이 서로 다릅니다.")
        out[no] = it
    return out


def limits(it, label):
    for k in ("lower", "upper"):
        it[k] = number(it[k], f"{label} {ITEM[k]}")
    if it["lower"] and it["upper"] and float(it["lower"]) > float(it["upper"]):
        raise Bad(f"{label}의 하한이 상한보다 큽니다.")


def parse_checks(raw, majors):
    """도면 번호가 없는 항목(외관, 재질 등)"""
    if not isinstance(raw, list) or not all(isinstance(i, dict) for i in raw):
        raise Bad("잘못된 요청입니다.")
    out = {}
    for r in raw:
        major, minor = clean(r.get("major")), clean(r.get("minor"))
        it = {k: clean(r.get(k)) for k in ITEM}
        if major not in majors:
            raise Bad(f"없는 대분류입니다: {major}")
        if not it["name"]:
            raise Bad(f"{major}의 검사 항목 이름이 비어 있습니다.")
        if (major, minor, it["name"]) in out:
            raise Bad(f"{major}에 '{it['name']}' 항목이 두 번 있습니다.")
        limits(it, f"{major} '{it['name']}'")
        out[major, minor, it["name"]] = it
    return {k: out[k] for m in majors for k in out if k[0] == m}


def diff_checks(old, new):
    out = []
    for k in [*old, *(k for k in new if k not in old)]:
        if k not in old:
            out.append(f"{k[0]} 추가: {k[2]} {new[k]['spec']}".rstrip())
        elif k not in new:
            out.append(f"{k[0]} 삭제: {k[2]} {old[k]['spec']}".rstrip())
        else:
            out += [f"{k[0]} '{k[2]}' {ITEM[f]}: {old[k][f] or '(없음)'} → {new[k][f] or '(없음)'}" for f in ITEM if old[k][f] != new[k][f]]
    if not out and list(old) != list(new):
        out.append("도면 번호가 없는 항목의 순서 변경")
    return out


def parse_material(d):
    v, raw, out = {k: clean(d.get(k)) for k in MATERIAL}, d.get("rows"), {}
    v["rev"] = v["rev"] or "00"
    if not v["name"]:
        raise Bad("재질 이름을 입력하세요.")
    if not isinstance(raw, list) or not all(isinstance(r, dict) for r in raw):
        raise Bad("잘못된 요청입니다.")
    for r in raw:
        it = {k: clean(r.get(k)) for k in MROW}
        if not it["name"]:
            raise Bad("항목 이름이 비어 있습니다.")
        limits(it, it["name"])
        if not (it["lower"] or it["upper"] or it["note"]):
            raise Bad(f"{it['name']}의 하한, 상한, 기준 중 하나는 입력하세요.")
        if (it["grp"], it["name"]) in out:
            raise Bad(f"{it['name']} 항목이 두 번 있습니다.")
        out[it["grp"], it["name"]] = it
    if not out:
        raise Bad("기준 항목을 하나 이상 입력하세요.")
    return v, out


def diff_material(a, old, b, new):
    out = [f"{MATERIAL[k]}: {a[k] or '(없음)'} → {b[k] or '(없음)'}" for k in MATERIAL if a[k] != b[k]]
    out += [f"삭제: {k[1]}" for k in old if k not in new] + [f"추가: {k[1]}" for k in new if k not in old]
    out += [f"{k[1]} {MROW[f]}: {old[k][f] or '(없음)'} → {new[k][f] or '(없음)'}" for k in new if k in old for f in MROW if old[k][f] != new[k][f]]
    return out or (["항목 순서 변경"] if list(old) != list(new) else [])


def daily_key(r):
    """일상점검 여부를 찾는 열쇠. DIM'S는 번호, 나머지는 순서가 바뀌어도 그대로인 분류와 이름을 쓴다."""
    return str(int(r["no"])) if r.get("no") else json.dumps([clean(r.get(k)) for k in ("major", "minor", "name")], ensure_ascii=False)


def diff_items(old, new):
    out = []
    for no in sorted(old.keys() | new.keys()):
        if no not in old:
            out.append(f"{no}번 추가: {new[no]['name']} {new[no]['spec']}".rstrip())
        elif no not in new:
            out.append(f"{no}번 삭제: {old[no]['name']} {old[no]['spec']}".rstrip())
        else:
            out += [f"{no}번 {ITEM[k]}: {old[no][k] or '(없음)'} → {new[no][k] or '(없음)'}"
                    for k in ITEM if old[no][k] != new[no][k]]
    return out


def diff_balloons(old, new):
    old, new = ({b["no"]: (b["page"], b["x"], b["y"]) for b in v} for v in (old, new))
    groups = (("추가", new.keys() - old.keys()), ("삭제", old.keys() - new.keys()),
              ("이동", {n for n in old.keys() & new.keys() if old[n] != new[n]}))
    return " / ".join(f"{label}: {', '.join(f'{n}번' for n in sorted(ns))}" for label, ns in groups if ns)


def add_history(pid, std_rev, change, reason="", author="", approver=""):
    g.con.execute("INSERT INTO history(part_id,std_rev,at,change,reason,author,approver) VALUES(?,?,?,?,?,?,?)",
                  (pid, std_rev, datetime.now().strftime("%Y-%m-%d %H:%M"), change, reason, author, approver))


def drawing_revs(did):
    revs = rows("SELECT * FROM revs WHERE drawing_id=? ORDER BY is_current DESC, id DESC", did)
    for r in revs:
        r["balloons"] = rows("SELECT no,page,x,y FROM balloons WHERE rev_id=? ORDER BY no", r["id"])
        r["numberings"] = rows("""SELECT num,at,author,change,reason,json_array_length(balloons) count
                                  FROM numberings WHERE rev_id=? ORDER BY num DESC""", r["id"])
        if ROLES[g.user["role"]] < 2:
            del r["filename"]
    return revs


def version_ok(d, row):
    if d.get("version") != row["version"]:
        raise Bad("그 사이 다른 사람이 먼저 수정했습니다. 새로고침한 뒤 다시 수정하세요.", 409)


def fingerprint(pw):
    return hashlib.sha256(pw.encode()).hexdigest()


def load_user():
    """요청마다 계정을 다시 확인하므로 중지·권한 변경·비밀번호 변경이 바로 적용된다."""
    uid, fp = session.get("uid"), session.get("fp")
    r = uid and g.con.execute("SELECT * FROM users WHERE id=? AND active=1", (uid,)).fetchone()
    return dict(r) if r and fingerprint(r["password"]) == fp else None


def sign_in(uid, hashed):
    session.clear()
    session.update(uid=uid, fp=fingerprint(hashed))
    session.permanent = True


def has_admin():
    return bool(g.con.execute("SELECT 1 FROM users WHERE role='admin' AND active=1").fetchone())


def new_password(v):
    pw = str(v or "")
    if len(pw) < 8:
        raise Bad("비밀번호는 8자 이상이어야 합니다.")
    return generate_password_hash(pw)


def user_name(d):
    name = clean(d.get("name"))
    if not name:
        raise Bad("이름을 입력하세요.")
    return name


def login_id(d):
    v = clean(d.get("login")).casefold()
    if not v or len(v.split()) > 1:
        raise Bad("아이디를 공백 없이 입력하세요.")
    return v


TAKEN = "같은 품번·차종의 폐지된 기준서가 있습니다. '폐지된 기준서도 보기'에서 찾아 상태를 바꾸세요."


def overlapping(part_no, car_model, skip=()):
    """같은 품번에서 차종이 하나라도 겹치는, 폐지되지 않은 기준서"""
    want = car_set(car_model)
    return [r for r in rows("SELECT id,car_model,drawing_id FROM parts WHERE part_no=? AND status<>'폐지' ORDER BY id", part_no)
            if r["id"] not in skip and want & car_set(r["car_model"])]


def no_overlap(v, skip=()):
    hit = v["status"] != "폐지" and overlapping(v["part_no"], v["car_model"], skip)
    if hit:
        raise Bad(f"{v['part_no']}의 다른 기준서와 차종이 겹칩니다: {hit[0]['car_model'] or '차종 미지정'}")


def applied(did):
    return rows("""SELECT id,part_no,name,car_model FROM parts WHERE drawing_id=? AND status<>'폐지'
                   ORDER BY car_model,part_no""", did)


def create_app(home, folder=None, demo=False):
    """home: 이 PC의 설정·사본 폴더, folder: 데이터 폴더(없으면 저장된 연결을 사용)"""
    home = Path(home).resolve()
    home.mkdir(parents=True, exist_ok=True)
    conf_path = home / "config.json"

    def save_conf():
        conf_path.write_text(json.dumps(conf), encoding="utf-8")
        conf_path.chmod(0o600)

    try:
        conf = json.loads(conf_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        conf = {}
    if "secret" not in conf:
        conf["secret"] = secrets.token_hex(32)
        save_conf()

    app = Flask(__name__)
    app.secret_key = conf["secret"]
    app.json.ensure_ascii = False
    app.config.update(MAX_CONTENT_LENGTH=60 * 1024 * 1024, SESSION_COOKIE_SAMESITE="Strict",
                      SESSION_COOKIE_NAME="inspection_" + hashlib.sha256(str(home).encode()).hexdigest()[:8], SESSION_REFRESH_EACH_REQUEST=False, PERMANENT_SESSION_LIFETIME=timedelta(hours=12))
    fails = {}
    link = {"path": str(folder or conf.get("folder") or ""), "store": None}

    def store():
        if not link["path"]:
            raise NotConnected
        if not link["store"]:
            root = db.find(Path(link["path"]))
            if not root or db.is_sync_folder(root) and not demo:
                raise NotConnected
            link["store"] = Store(root, home)
        return link["store"]

    def write(fn):
        """최신 DB의 사본에서 fn을 실행하고 새 버전으로 올린다. 다른 PC가 먼저 저장했으면 최신본에서 다시 한다."""
        @functools.wraps(fn)
        def run(*a, **kw):
            st = store()
            try:
                for attempt in range(25):
                    if attempt:
                        time.sleep(random.uniform(.02, .1) * min(attempt, 5))
                    base, tmp = st.checkout()
                    g.pop("con").close()
                    g.con = db.connect(tmp)
                    try:
                        g.con.executescript(db.ADDED)
                        out = fn(*a, **kw)
                        g.con.close()
                        st.publish(base, tmp)
                        g.done = True
                        return out
                    except Conflict:
                        continue
                    except PermissionError:
                        raise Bad("네트워크 폴더에 쓰기 권한이 없습니다. 폴더 관리자에게 권한을 요청하세요.", 403)
                    except OSError as e:
                        raise NotConnected from e
                    finally:
                        g.con.close()
                        tmp.unlink(missing_ok=True)
                raise Bad("여러 사람이 동시에 저장하고 있습니다. 잠시 뒤 다시 저장하세요.", 409)
            finally:
                made = g.pop("made", None)
                if made and not g.get("done"):
                    shutil.rmtree(made[0], ignore_errors=True)
        return run

    @app.before_request
    def guard():
        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("Origin")
            if origin and urlsplit(origin).netloc != request.host:
                raise Bad("다른 사이트에서 온 요청은 처리하지 않습니다.", 403)
        if request.path in ("/", "/api/state", "/api/connect", "/api/logout") or request.path.startswith(("/static/", "/logo/")):
            return
        g.con = store().open()
        if request.path in ("/api/setup", "/api/login"):
            return
        g.user = load_user()
        if not g.user:
            raise Bad("로그인이 필요합니다.", 401)
        if request.path == "/api/me/password":
            need = 2   # 보기 계정은 여럿이 함께 쓸 수 있어 관리자만 바꾼다
        elif g.user["must_change"]:
            raise Bad("먼저 비밀번호를 바꿔야 합니다.", 403)
        elif request.path.startswith(("/api/users", "/api/logo")) or (request.path == "/api/settings" and request.method != "GET"):
            need = 3
        elif request.method not in ("GET", "HEAD") or request.path.startswith("/files/"):
            need = 2
        else:
            need = 1
        if ROLES[g.user["role"]] < need:
            raise Bad("이 작업을 할 권한이 없습니다.", 403)

    @app.teardown_request
    def close(exc):
        con = g.pop("con", None)
        if con:
            con.close()

    @app.after_request
    def headers(r):
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
        if request.path.startswith(("/api/", "/static/")) or request.path == "/":
            r.headers["Cache-Control"] = "no-cache"
        return r

    @app.errorhandler(Bad)
    def bad(e):
        return jsonify(error=e.msg), e.code

    @app.errorhandler(NotConnected)
    def offline(e):
        return jsonify(error="네트워크 폴더에 연결할 수 없습니다. 사내망 연결과 폴더 접근 권한을 확인하세요."), 503

    @app.errorhandler(413)
    def too_big(e):
        return jsonify(error="파일이 너무 큽니다. 60MB 이하로 올려주세요."), 413

    @app.get("/")
    def index():
        return send_file(Path(__file__).parent / "static" / "index.html")

    # ── 연결·로그인 ──
    def added(sql, *a):
        """v1.0.0 뒤에 더한 표를 읽는다. 예전 데이터라 표가 아직 없으면 빈 목록."""
        try:
            return rows(sql, *a)
        except sqlite3.OperationalError as e:
            if "no such table" not in str(e):
                raise
            return []

    def setting(name):
        r = added("SELECT value FROM settings WHERE key=?", name)
        return r[0]["value"] if r else None

    def logo_folder():
        return setting("logo")

    def print_conf():
        return {"slots": ["작성", "검토", "승인"], "paper": "A4", "orient": "portrait", **json.loads(setting("print") or "{}")}

    def majors():
        return json.loads(setting("majors") or '["외관", "재질", "기타"]')

    def names(raw, most, label):
        if not isinstance(raw, list):
            raise Bad("잘못된 요청입니다.")
        out = [clean(s) for s in raw if clean(s)]
        if len(out) > most or len(set(out)) < len(out) or any(len(s) > 10 for s in out):
            raise Bad(f"{label} 서로 다른 이름으로 {most}칸까지, 한 칸에 10글자까지 쓸 수 있습니다.")
        return out

    # ── 출력·결재 설정 ──
    @app.get("/api/settings")
    def settings():
        mine = added("SELECT folder FROM signatures WHERE login=?", g.user["login"])
        return jsonify(**print_conf(), majors=majors(), signature=mine[0]["folder"] if mine else None)

    @app.put("/api/settings")
    @write
    def settings_save():
        d = body()
        slots = names(d.get("slots"), 6, "결재란은")
        if "majors" in d:
            new = names(d["majors"], 8, "대분류는")
            if DIMS in new:
                raise Bad(f"{DIMS}는 항상 있는 대분류라 따로 넣지 않아도 됩니다.")
            g.con.execute("INSERT OR REPLACE INTO settings VALUES('majors',?)", (json.dumps(new),))
        if d.get("paper") not in ("A4", "A3") or d.get("orient") not in ("portrait", "landscape"):
            raise Bad("용지 크기와 방향을 선택하세요.")
        g.con.execute("INSERT OR REPLACE INTO settings VALUES('print',?)",
                      (json.dumps({"slots": slots, "paper": d["paper"], "orient": d["orient"]}),))
        g.con.commit()
        return jsonify(ok=True)

    @app.put("/api/me/signature")
    @write
    def signature_set():
        g.con.execute("INSERT OR REPLACE INTO signatures VALUES(?,?)", (g.user["login"], picture("sign.png", (800, 400), True)))
        g.con.commit()
        return jsonify(ok=True)

    @app.delete("/api/me/signature")
    @write
    def signature_delete():
        g.con.execute("DELETE FROM signatures WHERE login=?", (g.user["login"],))
        g.con.commit()
        return jsonify(ok=True)

    @app.get("/sign/<folder>.png")
    def signature(folder):
        if not re.fullmatch(r"[0-9a-f]{32}", folder):
            abort(404)
        return send_file(local_copy(folder, "sign.png"), max_age=86400)

    def approval_state(p):
        """결재 도장은 찍을 때의 내용에만 유효하다. 규격·기본정보·도면·번호가 바뀌면 stamp가 달라져 저절로 빠진다."""
        cur = g.con.execute("SELECT id,version FROM revs WHERE drawing_id=? AND is_current=1", (p["drawing_id"],)).fetchone()
        stamp = f"{p['version']}.{cur['id']}.{cur['version']}" if cur else f"{p['version']}"
        m = added("SELECT m.id,m.version FROM part_material x JOIN materials m ON m.id=x.material_id WHERE x.part_id=?", p["id"])
        if m:
            stamp += f".m{m[0]['id']}.{m[0]['version']}"
        done = {s["slot"]: s for s in added("SELECT slot,login,name,folder,at FROM signs WHERE part_id=? AND stamp=?", p["id"], stamp)}
        return stamp, [done.get(s, {"slot": s}) for s in print_conf()["slots"]]

    @app.put("/api/parts/<int:pid>/sign")
    @write
    def sign(pid):
        d = body()
        p = one("SELECT * FROM parts WHERE id=?", pid)
        stamp, approvals = approval_state(p)
        if d.get("stamp") != stamp:
            raise Bad("그 사이 내용이 바뀌었습니다. 새 내용을 확인한 뒤 다시 결재하세요.", 409)
        slot = next((a for a in approvals if a["slot"] == d.get("slot")), None)
        if not slot:
            raise Bad("없는 결재란입니다. 화면을 새로 여세요.")
        mine, now = slot.get("login") in (None, g.user["login"]), datetime.now().strftime("%Y-%m-%d %H:%M")
        if d.get("on"):
            if not mine:
                raise Bad(f"{slot['name']}님이 이미 결재했습니다.", 403)
            cur = g.con.execute("SELECT id,balloons_ok FROM revs WHERE drawing_id=? AND is_current=1", (p["drawing_id"],)).fetchone()
            if not g.con.execute("SELECT 1 FROM items WHERE part_id=? UNION ALL SELECT 1 FROM checks WHERE part_id=?", (pid, pid)).fetchone():
                raise Bad("규격표가 비어 있어 결재할 수 없습니다.")
            if cur and g.con.execute("SELECT 1 FROM items WHERE part_id=?", (pid,)).fetchone() and (p["checked_rev_id"] != cur["id"] or not cur["balloons_ok"]):
                raise Bad("규격표나 도면 번호가 현재 도면 기준으로 확인되지 않아 결재할 수 없습니다.")
            sig = added("SELECT folder FROM signatures WHERE login=?", g.user["login"])
            if not sig:
                raise Bad("등록된 서명이 없습니다. '설정'에서 내 서명을 먼저 등록하세요.")
            g.con.execute("INSERT OR REPLACE INTO signs VALUES(?,?,?,?,?,?,?)",
                          (pid, slot["slot"], g.user["login"], g.user["name"], sig[0]["folder"], now, stamp))
        else:
            if not mine and g.user["role"] != "admin":
                raise Bad("본인의 결재만 취소할 수 있습니다.", 403)
            if not slot.get("login"):
                raise Bad("결재되지 않은 칸입니다.")
            g.con.execute("DELETE FROM signs WHERE part_id=? AND slot=?", (pid, slot["slot"]))
        add_history(pid, p["std_rev"], f"결재{'' if d.get('on') else ' 취소'}: {slot['slot']}", author=g.user["name"])
        g.con.commit()
        return jsonify(ok=True)

    @app.get("/logo/<folder>.png")
    def logo(folder):
        """로그인 화면에도 보여야 하므로 로그인 없이 열리지만, 지금 쓰는 로고만 내준다."""
        g.con = store().open()
        if folder != logo_folder():
            abort(404)
        return send_file(local_copy(folder, "logo.png"), max_age=86400)

    def picture(name, size, trim=False):
        """올린 그림을 네트워크 폴더에 저장하고 폴더 이름을 돌려준다."""
        f = request.files.get("file")
        if not f or not f.filename:
            raise Bad("그림 파일을 선택하세요. PNG나 JPG를 쓸 수 있습니다.")
        if "made" not in g:  # 충돌로 다시 실행될 때는 이미 올린 파일을 그대로 쓴다
            dest = store().root / "drawings" / uuid.uuid4().hex
            dest.mkdir()
            g.made = (dest, 0)
            try:
                render_picture(f.stream, dest / name, size, trim)
            except ValueError as e:
                raise Bad(str(e))
        return g.made[0].name

    @app.put("/api/logo")
    @write
    def logo_set():
        g.con.execute("INSERT OR REPLACE INTO settings VALUES('logo',?)", (picture("logo.png", (1200, 400)),))
        g.con.commit()
        return jsonify(ok=True)

    @app.delete("/api/logo")
    @write
    def logo_delete():
        g.con.execute("DELETE FROM settings WHERE key='logo'")
        g.con.commit()
        return jsonify(ok=True)

    @app.get("/api/state")
    def state():
        out = dict(demo=demo, path=link["path"], connected=False,
                   user=None, needs_setup=False, version=None, logo=None, app=VERSION)
        try:
            out["version"] = f"{store().id}-{store().number()}"
            g.con = store().open()
            u = load_user()
            out.update(connected=True, needs_setup=not has_admin(), logo=logo_folder(),
                       user=u and {k: u[k] for k in ("login", "name", "role", "must_change")})
        except NotConnected:
            pass
        return jsonify(out)

    @app.post("/api/connect")
    def connect_folder():
        if demo:
            raise Bad("예시에서는 데이터 폴더를 바꿀 수 없습니다.", 403)
        d = body()
        raw = str(d.get("path") or "").strip().strip('"').strip()
        path = Path(raw)
        if not raw or not path.is_absolute():
            raise Bad("폴더의 전체 경로를 입력하세요. 예: \\\\서버\\공유폴더\\검사기준서")
        if db.is_sync_folder(path):
            raise Bad("OneDrive 같은 동기화 폴더는 여러 명이 동시에 저장하면 내용이 사라질 수 있어 쓸 수 없습니다. 사내 네트워크 폴더를 선택하세요.")
        try:
            if not path.is_dir():
                raise Bad("폴더를 찾을 수 없습니다. 경로와 네트워크 연결을 확인하세요.")
            root = db.find(path)
            if not root:
                if not d.get("create"):
                    return jsonify(need_create=True)
                root = Store.create(path, home).root
            new = Store(root, home)
            new.number()
        except PermissionError:
            raise Bad("이 폴더에 접근하거나 저장할 권한이 없습니다.", 403)
        except (OSError, NotConnected, Conflict):
            raise Bad("이 폴더에 연결하지 못했습니다. 네트워크 상태를 확인하고 다시 시도하세요.")
        link.update(path=str(root), store=new)
        conf["folder"] = str(root)
        save_conf()
        return jsonify(ok=True)

    @app.post("/api/setup")
    @write
    def setup():
        if has_admin():
            raise Bad("관리자 계정이 이미 있습니다.", 403)
        d = body()
        login, name, hashed = login_id(d), user_name(d), new_password(d.get("password"))
        try:
            uid = g.con.execute("INSERT INTO users(login,name,role,password) VALUES(?,?,'admin',?)", (login, name, hashed)).lastrowid
        except sqlite3.IntegrityError:
            raise Bad("이미 있는 아이디입니다.")
        g.con.commit()
        sign_in(uid, hashed)
        return jsonify(ok=True)

    @app.post("/api/login")
    def login():
        d, now = body(), time.time()
        login = clean(d.get("login")).casefold()
        recent = [t for t in fails.get(login, []) if now - t < 300]
        if len(recent) >= 5:
            raise Bad("로그인에 5번 실패했습니다. 5분 뒤에 다시 시도하세요.", 429)
        u = g.con.execute("SELECT id,password FROM users WHERE login=? AND active=1", (login,)).fetchone()
        if not u or not check_password_hash(u["password"], str(d.get("password") or "")):
            fails[login] = recent + [now]
            raise Bad("아이디 또는 비밀번호가 맞지 않습니다.", 401)
        fails.pop(login, None)
        sign_in(u["id"], u["password"])
        return jsonify(ok=True)

    @app.put("/api/me/password")
    @write
    def my_password():
        d = body()
        if not check_password_hash(g.user["password"], str(d.get("old") or "")):
            raise Bad("지금 비밀번호가 맞지 않습니다.")
        if d.get("old") == d.get("new"):
            raise Bad("지금과 다른 비밀번호를 입력하세요.")
        hashed = new_password(d.get("new"))
        g.con.execute("UPDATE users SET password=?,must_change=0,version=version+1 WHERE id=?", (hashed, g.user["id"]))
        g.con.commit()
        sign_in(g.user["id"], hashed)
        return jsonify(ok=True)

    # ── 계정 (관리자) ──
    @app.get("/api/users")
    def users():
        return jsonify(rows("SELECT id,login,name,role,active,must_change,version FROM users ORDER BY active DESC,name"))

    def role_of(d):
        if d.get("role") not in ROLES:
            raise Bad("권한을 선택하세요.")
        return d["role"]

    @app.post("/api/users")
    @write
    def user_add():
        d = body()
        role = role_of(d)
        try:
            uid = g.con.execute("INSERT INTO users(login,name,role,password,must_change) VALUES(?,?,?,?,?)",
                                (login_id(d), user_name(d), role, new_password(d.get("password")), int(role != "viewer"))).lastrowid
        except sqlite3.IntegrityError:
            raise Bad("이미 있는 아이디입니다.")
        g.con.commit()
        return jsonify(id=uid)

    @app.put("/api/users/<int:uid>")
    @write
    def user_edit(uid):
        d = body()
        old = one("SELECT * FROM users WHERE id=?", uid)
        version_ok(d, old)
        role = role_of(d)
        pw, change = old["password"], old["must_change"]
        if d.get("password"):
            pw, change = new_password(d["password"]), int(uid != g.user["id"])
        if role == "viewer":
            change = 0
        g.con.execute("UPDATE users SET name=?,role=?,active=?,password=?,must_change=?,version=version+1 WHERE id=?",
                      (user_name(d), role, int(bool(d.get("active"))), pw, change, uid))
        if not has_admin():
            raise Bad("관리자가 한 명도 남지 않게 됩니다. 다른 관리자를 먼저 지정하세요.")
        g.con.commit()
        if uid == g.user["id"]:
            sign_in(uid, pw)
        return jsonify(ok=True)

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify(ok=True)

    # ── 기준서 ──
    @app.get("/api/parts")
    def parts():
        words = [key(w) for w in clean(request.args.get("q")).split()]
        out = []
        for p in rows("""SELECT p.id,p.part_no,p.name,p.car_model,p.status,p.std_rev,p.safety,
                         d.drawing_no,r.rev FROM parts p
                         LEFT JOIN drawings d ON d.id=p.drawing_id
                         LEFT JOIN revs r ON r.drawing_id=d.id AND r.is_current=1
                         ORDER BY p.name,p.part_no,p.car_model"""):
            if p["status"] == "폐지" and not request.args.get("all"):
                continue
            hay = "|".join(key(p[k]) for k in ("part_no", "name", "car_model", "drawing_no"))
            if all(w in hay for w in words):
                out.append(p)
        return jsonify(out)

    @app.get("/api/parts/<int:pid>")
    def part(pid):
        return jsonify(part_full(pid))

    @app.post("/api/export")
    def export():
        """고른 기준서를 엑셀로 만든다. 저장하지 않지만 한꺼번에 가져가는 일이라 등록·개정 권한이 필요하다."""
        ids = body().get("ids")
        if not isinstance(ids, list) or not ids or not all(type(i) is int for i in ids):
            raise Bad("내보낼 기준서가 없습니다.")
        return send_file(io.BytesIO(excel.book([part_full(i) for i in dict.fromkeys(ids)])), as_attachment=True, download_name="수입검사기준서.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    def part_full(pid):
        p = one("SELECT * FROM parts WHERE id=?", pid, missing="검사기준서를 찾을 수 없습니다.")
        minors = {r["no"]: r["minor"] for r in added("SELECT no,minor FROM item_minors WHERE part_id=?", pid)}
        p["items"] = [{**i, "minor": minors.get(i["no"], "")} for i in rows("SELECT * FROM items WHERE part_id=? ORDER BY no", pid)]
        p["majors"], flags = part_majors(pid), daily_of(pid)
        p["checks"] = [{**c, "label": f"{c['major']}-{c['seq']}"} for m in p["majors"]
                       for c in added("SELECT * FROM checks WHERE part_id=? AND major=? ORDER BY seq", pid, m)]
        for r in p["items"] + p["checks"]:
            r.update(flags.get(daily_key(r), dict.fromkeys(DAILY, False)))
        mid = material_of(pid)
        p["material_id"], p["material"] = mid, mid and material_full(one("SELECT * FROM materials WHERE id=?", mid))
        p["history"] = rows("SELECT * FROM history WHERE part_id=? ORDER BY id DESC", pid)
        p["stamp"], p["approvals"] = approval_state(p)
        p["print"] = {k: v for k, v in print_conf().items() if k != "slots"}
        p["drawing"], p["variants"], p["spec_checked"] = None, [], True
        if p["drawing_id"]:
            d = p["drawing"] = one("SELECT * FROM drawings WHERE id=?", p["drawing_id"])
            d["revs"] = drawing_revs(d["id"])
            p["spec_checked"] = not p["items"] or p["checked_rev_id"] == d["revs"][0]["id"]
            p["variants"] = rows("""SELECT id,part_no,car_model FROM parts WHERE drawing_id=? AND
                                    (status<>'폐지' OR id=?) ORDER BY car_model,part_no""", d["id"], pid)
        return p

    def part_majors(pid):
        """설정의 대분류에, 설정에서는 빠졌지만 이 기준서가 이미 쓰는 것을 더한다."""
        out = majors()
        return out + [r["major"] for r in added("SELECT DISTINCT major FROM checks WHERE part_id=? ORDER BY major", pid) if r["major"] not in out]

    def daily_of(pid):
        return {r["item"]: {k: bool(r[k]) for k in DAILY} for r in added("SELECT * FROM daily WHERE part_id=?", pid)}

    def material_of(pid):
        r = added("SELECT material_id FROM part_material WHERE part_id=?", pid)
        return r[0]["material_id"] if r else None

    def material_full(m):
        m["rows"] = rows("SELECT grp,name,unit,lower,upper,note FROM material_rows WHERE material_id=? ORDER BY seq", m["id"])
        return m

    def link_material(pid, mid):
        g.con.execute("DELETE FROM part_material WHERE part_id=?", (pid,))
        if mid:
            g.con.execute("INSERT INTO part_material VALUES(?,?)", (pid, mid))

    # ── 밀시트 기준 (재질별로 한 번 등록해 여러 품번이 함께 쓴다) ──
    @app.get("/api/materials")
    def materials():
        out = added("SELECT * FROM materials ORDER BY name")
        for m in out:
            material_full(m)
            m["history"] = rows("SELECT rev,at,change,reason,author FROM material_history WHERE material_id=? ORDER BY id DESC", m["id"])
            m["parts"] = rows("""SELECT p.id,p.part_no,p.name,p.car_model FROM part_material x JOIN parts p ON p.id=x.part_id
                                 WHERE x.material_id=? AND p.status<>'폐지' ORDER BY p.part_no,p.car_model""", m["id"])
        return jsonify(out)

    def material_write(mid, v, new, change, reason):
        g.con.execute("DELETE FROM material_rows WHERE material_id=?", (mid,))
        g.con.executemany("INSERT INTO material_rows VALUES(?,?,?,?,?,?,?,?)", [(mid, n, *r.values()) for n, r in enumerate(new.values(), 1)])
        g.con.execute("INSERT INTO material_history(material_id,rev,at,change,reason,author) VALUES(?,?,?,?,?,?)",
                      (mid, v["rev"], datetime.now().strftime("%Y-%m-%d %H:%M"), "\n".join(change), reason, g.user["name"]))
        g.con.commit()

    @app.post("/api/materials")
    @write
    def material_add():
        v, new = parse_material(body())
        try:
            mid = g.con.execute("INSERT INTO materials(name,spec_no,rev,note) VALUES(:name,:spec_no,:rev,:note)", v).lastrowid
        except sqlite3.IntegrityError:
            raise Bad("같은 이름의 재질이 이미 있습니다.")
        material_write(mid, v, new, ["처음 등록"], clean(body().get("reason")) or "제정")
        return jsonify(id=mid)

    @app.put("/api/materials/<int:mid>")
    @write
    def material_edit(mid):
        d, old = body(), material_full(one("SELECT * FROM materials WHERE id=?", mid))
        version_ok(d, old)
        v, new = parse_material(d)
        change = diff_material(old, {(r["grp"], r["name"]): r for r in old["rows"]}, v, new)
        if not change:
            raise Bad("바뀐 내용이 없습니다.")
        if not clean(d.get("reason")):
            raise Bad("변경 사유를 입력하세요.")
        try:
            g.con.execute("UPDATE materials SET name=:name,spec_no=:spec_no,rev=:rev,note=:note,version=version+1 WHERE id=:id", {**v, "id": mid})
        except sqlite3.IntegrityError:
            raise Bad("같은 이름의 재질이 이미 있습니다.")
        material_write(mid, v, new, change, clean(d.get("reason")))
        return jsonify(ok=True)

    def part_values():
        d = body()
        v = {k: clean(d.get(k)) for k in PART}
        v["safety"], v["status"] = v["safety"] or "해당없음", v["status"] or "사용"
        if not v["part_no"] or not v["name"]:
            raise Bad("품번과 품명은 꼭 입력하세요.")
        v["car_model"] = ", ".join(cars(v["car_model"]))
        v["drawing_id"] = ref("drawings", d.get("drawing_id"), "도면")
        return v

    @app.post("/api/parts")
    @write
    def part_add():
        v = part_values()
        no_overlap(v)
        try:
            cur = g.con.execute(f"INSERT INTO parts({','.join(v)}) VALUES({','.join('?' * len(v))})", tuple(v.values()))
        except sqlite3.IntegrityError:
            raise Bad(TAKEN)
        link_material(cur.lastrowid, ref("materials", body().get("material_id"), "밀시트 기준"))
        g.con.commit()
        return jsonify(id=cur.lastrowid)

    @app.put("/api/parts/<int:pid>")
    @write
    def part_edit(pid):
        v = part_values()
        g.con.execute("BEGIN IMMEDIATE")
        old = one("SELECT * FROM parts WHERE id=?", pid)
        version_ok(body(), old)
        if cars(old["car_model"]) == cars(v["car_model"]):
            v["car_model"] = old["car_model"]
        if any(old[k] != v[k] for k in ("part_no", "car_model", "status")):
            no_overlap(v, [pid])
        change = [f"{PART[k]}: {old[k] or '(없음)'} → {v[k] or '(없음)'}" for k in PART if old[k] != v[k]]
        if old["drawing_id"] != v["drawing_id"]:
            a, b = (one("SELECT drawing_no FROM drawings WHERE id=?", i)["drawing_no"] if i else "(없음)"
                    for i in (old["drawing_id"], v["drawing_id"]))
            change.append(f"도면: {a} → {b}")
        if "material_id" in body():  # v1.0.2 프로그램은 이 값을 보내지 않는다
            was, now = material_of(pid), ref("materials", body()["material_id"], "밀시트 기준")
            if was != now:
                a, b = (one("SELECT name FROM materials WHERE id=?", i)["name"] if i else "(없음)" for i in (was, now))
                change.append(f"밀시트 기준: {a} → {b}")
                link_material(pid, now)
        try:
            g.con.execute(f"UPDATE parts SET version=version+1,{','.join(k + '=?' for k in v)} WHERE id=?", (*v.values(), pid))
        except sqlite3.IntegrityError:
            raise Bad(TAKEN)
        if change:
            add_history(pid, old["std_rev"], "\n".join(change), "기본정보 변경", g.user["name"])
        g.con.commit()
        return jsonify(ok=True)

    # ── 차종 합치기와 나누기 ──
    COPIED = {"items": "치수 규격", "item_minors": "소분류", "checks": "외관·재질 등", "daily": "일상점검", "part_material": "밀시트 기준"}

    def content(p):
        """두 기준서가 같은지 비교할 내용. 적용 차종과 작성자만 뺀다."""
        out = {t: p[k] for k, t in PART.items() if k not in ("part_no", "car_model")}
        out |= {"도면": p["drawing_id"], "기준서 개정": p["std_rev"], "승인": p["approver"], "도면 확인 상태": p["checked_rev_id"]}
        for table, title in COPIED.items():
            out[title] = sorted(json.dumps({k: v or "" for k, v in r.items() if k != "part_id"}, ensure_ascii=False) for r in added(f"SELECT * FROM {table} WHERE part_id=?", p["id"]))
        return out

    @app.get("/api/parts/duplicates")
    def duplicates():
        """같은 품번을 차종별로 따로 등록한 기준서. same은 합칠 수 있는 것, different는 내용이 달라 못 합치는 것."""
        groups, same, different = {}, [], []
        for p in rows("SELECT * FROM parts WHERE status<>'폐지' AND car_model<>'' ORDER BY part_no,id"):
            groups.setdefault(p["part_no"], []).append(p)
        for part_no, ps in groups.items():
            if len(ps) < 2:
                continue
            kinds = []
            for p in ps:
                c = content(p)
                kind = next((k for k in kinds if k[0] == c), None)
                if kind:
                    kind[1].append(p)
                else:
                    kinds.append((c, [p]))
            same += [dict(part_no=part_no, name=k[0]["name"], parts=[{f: p[f] for f in ("id", "version", "car_model")} for p in k]) for _, k in kinds if len(k) > 1]
            if len(kinds) > 1:
                different.append(dict(part_no=part_no, name=ps[0]["name"], cars=[", ".join(p["car_model"] for p in k) for _, k in kinds],
                                      diff=[t for t in kinds[0][0] if any(k[0][t] != kinds[0][0][t] for k in kinds)]))
        return jsonify(same=same, different=different)

    @app.post("/api/parts/merge")
    @write
    def merge():
        """내용이 같은 기준서를 첫 번째 것으로 합친다. 나머지는 지우지 않고 폐지로 남긴다."""
        groups = body().get("groups")
        if not isinstance(groups, list) or not groups or not all(isinstance(x, list) and all(isinstance(r, dict) for r in x) for x in groups):
            raise Bad("합칠 기준서를 선택하세요.")
        g.con.execute("BEGIN IMMEDIATE")
        for picked in groups:
            ps = []
            for r in picked:
                p = one("SELECT * FROM parts WHERE id=?", r.get("id"))
                version_ok(r, p)
                ps.append(p)
            if len({p["id"] for p in ps}) != len(ps) or len(ps) < 2:
                raise Bad("합칠 기준서를 두 개 이상 선택하세요.")
            keep, rest = ps[0], ps[1:]
            if any(p["part_no"] != keep["part_no"] or p["status"] == "폐지" or not cars(p["car_model"]) or content(p) != content(keep) for p in ps):
                raise Bad(f"{keep['part_no']}: 내용이 서로 달라 합칠 수 없습니다.")
            car = ", ".join(cars(",".join(p["car_model"] for p in ps)))
            no_overlap({**keep, "car_model": car}, [p["id"] for p in ps])
            for p in rest:
                g.con.execute("UPDATE parts SET status='폐지',version=version+1 WHERE id=?", (p["id"],))
                add_history(p["id"], p["std_rev"], f"[{car}] 기준서로 합침", "차종 합치기", g.user["name"])
            recar(keep, car, f"차종별 기준서 {len(ps)}개를 합침", "차종 합치기")
        g.con.commit()
        return jsonify(ok=True)

    def recar(p, car, what, reason):
        try:
            g.con.execute("UPDATE parts SET car_model=?,version=version+1 WHERE id=?", (car, p["id"]))
        except sqlite3.IntegrityError:
            raise Bad(TAKEN)
        add_history(p["id"], p["std_rev"], f"차종: {p['car_model']} → {car}\n{what}", reason, g.user["name"])

    def make_room(part_no, car):
        """폐지된 기준서가 같은 품번·차종 이름을 차지하고 있으면 이름 뒤에 표시를 붙여 비켜 둔다."""
        g.con.execute("UPDATE parts SET car_model=car_model||' (폐지 '||id||')',version=version+1 WHERE part_no=? AND car_model=? AND status='폐지'", (part_no, car))

    @app.post("/api/parts/<int:pid>/split")
    @write
    def split(pid):
        """고른 차종을 지금 내용 그대로 새 기준서로 떼어 낸다."""
        d = body()
        g.con.execute("BEGIN IMMEDIATE")
        p = one("SELECT * FROM parts WHERE id=?", pid)
        version_ok(d, p)
        picked, have = d.get("cars"), cars(p["car_model"])
        if not isinstance(picked, list) or not picked or not all(x in have for x in picked):
            raise Bad("나눌 차종을 선택하세요.")
        new, left = (", ".join(x for x in have if (x in picked) == on) for on in (True, False))
        if not left:
            raise Bad("이 기준서에 차종을 하나 이상 남겨 두세요.")
        make_room(p["part_no"], new)
        make_room(p["part_no"], left)
        recar(p, left, f"[{new}] 기준서를 따로 나눔", "차종 나누기")
        v = {k: x for k, x in p.items() if k != "id"} | {"car_model": new, "version": 0}
        nid = g.con.execute(f"INSERT INTO parts({','.join(v)}) VALUES({','.join('?' * len(v))})", tuple(v.values())).lastrowid
        for table in COPIED:
            cols = ",".join(r["name"] for r in rows(f"PRAGMA table_info({table})") if r["name"] != "part_id")
            g.con.execute(f"INSERT INTO {table}(part_id,{cols}) SELECT ?,{cols} FROM {table} WHERE part_id=?", (nid, pid))
        add_history(nid, p["std_rev"], f"[{p['car_model']}] 기준서에서 나눔", "차종 나누기", g.user["name"])
        g.con.commit()
        return jsonify(id=nid)

    @app.put("/api/parts/<int:pid>/items")
    @write
    def items_save(pid):
        d = body()
        new = parse_items(d.get("items"))
        g.con.execute("BEGIN IMMEDIATE")
        p = one("SELECT * FROM parts WHERE id=?", pid)
        version_ok(d, p)
        old = {r["no"]: {k: r[k] for k in ITEM} for r in rows("SELECT * FROM items WHERE part_id=?", pid)}
        change = diff_items(old, new)
        # v1.0.2 프로그램은 소분류와 도면 번호 없는 항목을 보내지 않는다. 그때는 있던 것을 그대로 둔다
        minors = {r["no"]: r["minor"] for r in rows("SELECT no,minor FROM item_minors WHERE part_id=?", pid)}
        for r in d["items"]:
            no = int(r["no"])
            if "minor" in r and clean(r["minor"]) != minors.get(no, ""):
                if no in old:
                    change.append(f"{no}번 소분류: {minors.get(no) or '(없음)'} → {clean(r['minor']) or '(없음)'}")
                minors[no] = clean(r["minor"])
        had = {(r["major"], r["minor"], r["name"]): {k: r[k] for k in ITEM} for r in rows("SELECT * FROM checks WHERE part_id=? ORDER BY major,seq", pid)}
        order = part_majors(pid)
        had = {k: had[k] for m in order for k in had if k[0] == m}
        checks = parse_checks(d["checks"], order) if "checks" in d else had
        change += diff_checks(had, checks)
        flags, kept = daily_of(pid), {}
        before = {str(no) for no in old} | {json.dumps(k, ensure_ascii=False) for k in had}
        sent = [*d["items"], *(d["checks"] if "checks" in d else [dict(zip(("major", "minor", "name"), k)) for k in had])]
        for r in sent:
            k = daily_key(r)
            was = flags.get(k, dict.fromkeys(DAILY, False))
            kept[k] = now = {f: r.get(f, was[f]) for f in DAILY}  # v1.0.4까지의 프로그램은 이 값을 보내지 않는다
            if not all(isinstance(v, bool) for v in now.values()):
                raise Bad("잘못된 요청입니다.")
            label = f"{int(r['no'])}번" if r.get("no") else f"{clean(r['major'])} '{clean(r['name'])}'"
            change += [f"{label} {t}: {'예' if was[f] else '아니오'} → {'예' if now[f] else '아니오'}" for f, t in DAILY.items() if k in before and was[f] != now[f]]
        reason, std_rev = clean(d.get("reason")), clean(d.get("std_rev")) or p["std_rev"] or "00"
        if change and (old or had) and not reason:
            raise Bad("변경 사유를 입력하세요.")
        cur = g.con.execute("SELECT id,rev FROM revs WHERE drawing_id=? AND is_current=1", (p["drawing_id"],)).fetchone()
        if not change:
            change = [f"도면 Rev {cur['rev']} 확인, 규격 변경 없음" if cur else "규격 변경 없음"]
        author = g.user["name"]
        approver = clean(d.get("approver")) or p["approver"]
        g.con.execute("DELETE FROM items WHERE part_id=?", (pid,))
        g.con.executemany(f"INSERT INTO items(part_id,no,{','.join(ITEM)}) VALUES(?,?,{','.join('?' * len(ITEM))})",
                          [(pid, no, *it.values()) for no, it in new.items()])
        g.con.execute("DELETE FROM item_minors WHERE part_id=?", (pid,))
        g.con.executemany("INSERT INTO item_minors VALUES(?,?,?)", [(pid, no, minors[no]) for no in new if minors.get(no)])
        g.con.execute("DELETE FROM daily WHERE part_id=?", (pid,))
        g.con.executemany("INSERT INTO daily VALUES(?,?,?,?)", [(pid, k, int(v["supplier"]), int(v["own"])) for k, v in kept.items() if any(v.values())])
        g.con.execute("DELETE FROM checks WHERE part_id=?", (pid,))
        seq = {}
        for (major, minor, _), it in checks.items():
            seq[major] = seq.get(major, 0) + 1
            g.con.execute(f"INSERT INTO checks(part_id,major,seq,minor,{','.join(ITEM)}) VALUES(?,?,?,?,{','.join('?' * len(ITEM))})",
                          (pid, major, seq[major], minor, *it.values()))
        g.con.execute("UPDATE parts SET version=version+1,std_rev=?,author=?,approver=?,checked_rev_id=? WHERE id=?",
                      (std_rev, author, approver, cur["id"] if cur else None, pid))
        add_history(pid, std_rev, "\n".join(change), reason, author, approver)
        g.con.commit()
        return jsonify(version=p["version"] + 1)

    # ── 도면 ──
    @app.get("/api/drawings")
    def drawings():
        out = rows("SELECT * FROM drawings ORDER BY drawing_no")
        for d in out:
            d["revs"] = drawing_revs(d["id"])
            d["parts"] = applied(d["id"])
        return jsonify(out)

    def add_rev(did, current, copy):
        rev, f = clean(request.form.get("rev")), request.files.get("file")
        if not rev:
            raise Bad("도면 리비전을 입력하세요.")
        if not f or not f.filename:
            raise Bad("도면 파일을 선택하세요.")
        filename = clean(f.filename).replace("\\", "/").split("/")[-1]
        ext = Path(filename).suffix.lower()
        if ext not in TYPES:
            raise Bad("PDF, TIF, PNG, JPG 도면만 등록할 수 있습니다.")
        prev = g.con.execute("SELECT id FROM revs WHERE drawing_id=? AND is_current=1", (did,)).fetchone()
        if g.con.execute("SELECT 1 FROM revs WHERE drawing_id=? AND rev=?", (did, rev)).fetchone():
            raise Bad(f"Rev {rev}은(는) 이미 등록되어 있습니다.")
        # 충돌로 다시 실행될 때는 이미 올린 도면 파일을 그대로 쓴다
        if "made" not in g:
            g.made = upload(f, ext)
        dest, pages = g.made
        if current:
            g.con.execute("UPDATE revs SET is_current=0 WHERE drawing_id=?", (did,))
        rid = g.con.execute("""INSERT INTO revs(drawing_id,rev,rev_date,note,filename,pages,is_current,balloons_ok,folder)
                               VALUES(?,?,?,?,?,?,?,?,?)""",
                            (did, rev, clean(request.form.get("rev_date")), clean(request.form.get("note")),
                             filename, pages, int(current), int(not (copy and prev)), dest.name)).lastrowid
        if copy and prev:
            g.con.execute("INSERT INTO balloons SELECT ?,no,page,x,y FROM balloons WHERE rev_id=? AND page<=?",
                          (rid, prev["id"], pages))
        g.con.commit()
        return rid

    def upload(f, ext):
        """이 PC에서 변환한 뒤 네트워크 폴더로 복사한다."""
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            src = Path(tmp) / f"original{ext}"
            f.save(src)
            try:
                pages = render(src, Path(tmp))
            except ValueError as e:
                raise Bad(str(e))
            dest = store().root / "drawings" / uuid.uuid4().hex
            dest.mkdir()
            try:
                for p in Path(tmp).iterdir():
                    shutil.copyfile(p, dest / p.name)
            except BaseException:
                shutil.rmtree(dest, ignore_errors=True)
                raise
        return dest, pages

    def applied_parts():
        """도면 등록 때 함께 적은 품번·품명·차종. 한 줄이 기준서 하나이고 차종은 쉼표로 여러 개 적을 수 있다."""
        try:
            raw = json.loads(request.form.get("parts") or "[]")
        except ValueError:
            raw = None
        if not isinstance(raw, list) or not all(isinstance(p, dict) for p in raw):
            raise Bad("잘못된 요청입니다.")
        out, seen = [], set()
        for p in raw:
            no, name = clean(p.get("part_no")), clean(p.get("name"))
            if not no or not name:
                raise Bad("적용 품번과 품명을 모두 입력하세요.")
            keys = {(no, c) for c in car_set(p.get("car_model"))}
            if keys & seen:
                raise Bad(f"{no}의 같은 차종을 두 번 적었습니다.")
            seen |= keys
            out.append((no, name, ", ".join(cars(p.get("car_model")))))
        return out

    @app.post("/api/drawings")
    @write
    def drawing_add():
        no, parts = clean(request.form.get("drawing_no")), applied_parts()
        if not no:
            raise Bad("도면번호를 입력하세요.")
        try:
            did = g.con.execute("INSERT INTO drawings(drawing_no,title) VALUES(?,?)",
                                (no, clean(request.form.get("title")) or (parts[0][1] if parts else ""))).lastrowid
        except sqlite3.IntegrityError:
            raise Bad("이미 등록된 도면번호입니다. 도면 목록에서 '새 리비전'으로 추가하세요.")
        for part_no, name, car in parts:
            hit = overlapping(part_no, car)
            old = hit[0] if hit else None
            if old and (len(hit) > 1 or car_set(old["car_model"]) != car_set(car)):
                raise Bad(f"{part_no}의 기준서가 이미 다른 차종 묶음으로 있습니다: {' / '.join(h['car_model'] or '차종 미지정' for h in hit)}. 적용 차종을 똑같이 적거나, 그 기준서의 '기본정보 수정'에서 차종을 먼저 고치세요.")
            if old and old["drawing_id"]:
                raise Bad(f"{part_no} {car}은(는) 이미 다른 도면에 연결되어 있습니다. 기준서의 '기본정보 수정'에서 도면을 바꾸세요.")
            if old:
                g.con.execute("UPDATE parts SET drawing_id=?,version=version+1 WHERE id=?", (did, old["id"]))
                add_history(old["id"], "", f"도면: (없음) → {no}", "도면 등록", g.user["name"])
            else:
                try:
                    g.con.execute("INSERT INTO parts(part_no,name,car_model,drawing_id) VALUES(?,?,?,?)", (part_no, name, car, did))
                except sqlite3.IntegrityError:
                    raise Bad(TAKEN)
        return jsonify(id=did, rev_id=add_rev(did, True, False))

    @app.post("/api/drawings/<int:did>/revs")
    @write
    def rev_add(did):
        one("SELECT id FROM drawings WHERE id=?", did)
        return jsonify(rev_id=add_rev(did, bool(request.form.get("current")), bool(request.form.get("copy"))))

    @app.put("/api/revs/<int:rid>/current")
    @write
    def rev_current(rid):
        r = one("SELECT drawing_id FROM revs WHERE id=?", rid)
        g.con.execute("UPDATE revs SET is_current=(id=?) WHERE drawing_id=?", (rid, r["drawing_id"]))
        g.con.commit()
        return jsonify(ok=True)

    @app.put("/api/revs/<int:rid>/balloons")
    @write
    def balloons_save(rid):
        d = body()
        raw, row = d.get("balloons"), one("SELECT pages,version FROM revs WHERE id=?", rid)
        version_ok(d, row)
        pages = row["pages"]
        if not isinstance(raw, list) or not all(isinstance(b, dict) for b in raw):
            raise Bad("잘못된 요청입니다.")
        out = {}
        for b in raw:
            no, page = positive(b.get("no"), "번호"), positive(b.get("page"), "쪽")
            x, y = b.get("x"), b.get("y")
            if no in out:
                raise Bad(f"{no}번이 도면에 두 번 있습니다.")
            if page > pages or not all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in (x, y)):
                raise Bad(f"{no}번 위치가 도면을 벗어났습니다.")
            out[no] = {"no": no, "page": page, "x": x, "y": y}
        new, reason = [out[n] for n in sorted(out)], clean(d.get("reason"))
        last = g.con.execute("SELECT num,balloons FROM numberings WHERE rev_id=? ORDER BY num DESC LIMIT 1", (rid,)).fetchone()
        change = diff_balloons(json.loads(last["balloons"]), new) if last else "처음 등록"
        if not change:
            raise Bad("바뀐 번호가 없습니다.")
        if not last and not new:
            raise Bad("번호를 하나 이상 넣으세요.")
        if last and not reason:
            raise Bad("변경 사유를 입력하세요.")
        g.con.execute("DELETE FROM balloons WHERE rev_id=?", (rid,))
        g.con.executemany("INSERT INTO balloons VALUES(?,:no,:page,:x,:y)".replace("?", str(int(rid))), new)
        g.con.execute("INSERT INTO numberings VALUES(?,?,?,?,?,?,?)",
                      (rid, last["num"] + 1 if last else 0, datetime.now().strftime("%Y-%m-%d %H:%M"), g.user["name"],
                       change, reason, json.dumps(new)))
        g.con.execute("UPDATE revs SET balloons_ok=1,version=version+1 WHERE id=?", (rid,))
        g.con.commit()
        return jsonify(ok=True)

    def numbering(rid, num):
        r = one("""SELECT n.num,n.at,n.author,n.change,n.reason,n.balloons,v.id,v.drawing_id,v.rev,v.pages,v.folder,v.is_current,
                   d.drawing_no,d.title,n.num=(SELECT MAX(num) FROM numberings WHERE rev_id=v.id) latest
                   FROM numberings n JOIN revs v ON v.id=n.rev_id JOIN drawings d ON d.id=v.drawing_id
                   WHERE n.rev_id=? AND n.num=?""", rid, num, missing="넘버링 도면을 찾을 수 없습니다.")
        r["balloons"], r["parts"] = json.loads(r["balloons"]), applied(r["drawing_id"])
        return r

    def describe(parts):
        """품번·품명별로 묶어 '품번 품명 [차종, 차종]' 목록으로 만든다."""
        groups = {}
        for p in parts:
            groups.setdefault((p["part_no"], p["name"]), []).append(p["car_model"])
        return [f"{no} {name}" + (f" [{', '.join(filter(None, cars))}]" if any(cars) else "") for (no, name), cars in groups.items()]

    @app.get("/api/numbered/<int:rid>/<int:num>")
    def numbered(rid, num):
        return jsonify(numbering(rid, num))

    @app.get("/numbered/<int:rid>/<int:num>.pdf")
    def numbered_pdf(rid, num):
        n = numbering(rid, num)
        name = f"{n['drawing_no']} Rev {n['rev']}-{num:02d}"
        old = "" if n["is_current"] and n["latest"] else "[구버전] "
        stamp = f"{old}넘버링 도면 {name}   {n['at']} {n['author']}   출력 {datetime.now():%Y-%m-%d %H:%M}"
        pdf = make_pdf([local_copy(n["folder"], f"{i}.png") for i in range(1, n["pages"] + 1)], n["balloons"], stamp, describe(n["parts"]), name,
                       logo_folder() and local_copy(logo_folder(), "logo.png"))
        return send_file(io.BytesIO(pdf), mimetype="application/pdf", as_attachment=True,
                         download_name=re.sub(r'[\\/:*?"<>|]', "_", name) + " 넘버링.pdf")

    def local_copy(folder, name):
        """도면은 등록 후 바뀌지 않으므로 이 PC에 한 번만 복사해 두고 쓴다."""
        st = store()
        local = st.cache / "drawings" / folder / name
        if not local.is_file():
            try:
                db.copy_new(st.root / "drawings" / folder / name, local)
            except FileNotFoundError:
                abort(404)
            except OSError as e:
                raise NotConnected from e
        return local

    @app.get("/pages/<folder>/<int:page>.png")
    def page_png(folder, page):
        if not re.fullmatch(r"[0-9a-f]{32}", folder):
            abort(404)
        return send_file(local_copy(folder, f"{page}.png"), max_age=86400)

    @app.get("/files/<int:rid>")
    def original(rid):
        r = one("SELECT filename,folder FROM revs WHERE id=?", rid)
        return send_file(local_copy(r["folder"], f"original{Path(r['filename']).suffix.lower()}"),
                         as_attachment=True, download_name=r["filename"])

    return app
