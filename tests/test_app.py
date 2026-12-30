import io, sys, unicodedata
from pathlib import Path
import pytest
from PIL import Image
sys.path.insert(0, str(Path(__file__).parents[1]))
import threading
from db import NotConnected, Store
from core import create_app


ADMIN = {"login": "admin", "name": "관리자", "password": "test-pass-1"}


def img(fmt="PNG", size=(400, 300)):
    b = io.BytesIO(); Image.new("RGB", size, "white").save(b, fmt); b.seek(0); return b


@pytest.fixture
def share(tmp_path):
    (tmp_path / "share").mkdir()
    return Store.create(tmp_path / "share", tmp_path / "pc1").root


@pytest.fixture
def app(tmp_path, share): return create_app(tmp_path / "pc1", share)


@pytest.fixture
def c(app):
    c = app.test_client()
    assert c.post("/api/setup", json=ADMIN).status_code == 200
    return c


def drawing(c, no="D-1", rev="A", file=None, name="a.png"):
    return c.post("/api/drawings", data={"drawing_no": no, "title": "스프링", "rev": rev, "file": (file or img(), name)})


def new_rev(c, did, rev, **kw):
    return c.post(f"/api/drawings/{did}/revs", data={"rev": rev, "file": (img(), "b.png"), **kw})


def part(c, **kw):
    d = {"part_no": "12345-67890", "name": "압축 스프링", "car_model": "QL"} | kw
    return c.post("/api/parts", json=d)


ITEM = {"no": 1, "name": "F1", "spec": "497.9~529.7", "lower": "497.9", "upper": "529.7", "gauge": "하중시험기"}


def save(c, pid, items, version, **kw):
    return c.put(f"/api/parts/{pid}/items", json={"items": items, "version": version, "std_rev": "00", "reason": "제정"} | kw)


@pytest.mark.parametrize("q", ["12345-67890", "1234567890", "스프링", "ql", "ql 스프링", unicodedata.normalize("NFD", "스프링")])
def test_search(c, q):
    part(c)
    assert len(c.get("/api/parts", query_string={"q": q}).json) == 1
    assert c.get("/api/parts", query_string={"q": "없는것"}).json == []


def test_obsolete_hidden(c):
    part(c, status="폐지")
    assert c.get("/api/parts").json == []
    assert len(c.get("/api/parts?all=1").json) == 1


def test_duplicate_part_rejected_but_other_car_ok(c):
    assert part(c).status_code == 200
    assert part(c).status_code == 400
    assert part(c, car_model="CK").status_code == 200


def account(app, c, role, login="user1", name="홍길동"):
    """계정을 만들고 로그인한 클라이언트를 돌려준다."""
    r = c.post("/api/users", json={"login": login, "name": name, "role": role, "password": "first-pass-1"})
    assert r.status_code == 200, r.json
    v = app.test_client()
    assert v.post("/api/login", json={"login": login, "password": "first-pass-1"}).status_code == 200
    if role != "viewer":
        assert v.get("/api/parts").status_code == 403   # 비밀번호를 바꾸기 전
        assert v.put("/api/me/password", json={"old": "first-pass-1", "new": "second-pass-1"}).status_code == 200
    return v


def test_nothing_visible_without_login(app, c):
    r = drawing(c).json
    rev = c.get("/api/drawings").json[0]["revs"][0]
    v = app.test_client()
    for url in ("/api/parts", "/api/drawings", "/api/users", f"/pages/{rev['folder']}/1.png", f"/files/{r['rev_id']}"):
        assert v.get(url).status_code == 401, url
    assert part(v).status_code == 401


def test_viewer_can_only_view(app, c):
    d = drawing(c).json
    pid = part(c, drawing_id=d["id"]).json["id"]
    rev = c.get("/api/drawings").json[0]["revs"][0]
    v = account(app, c, "viewer")
    assert v.get(f"/api/parts/{pid}").status_code == 200
    assert v.get(f"/pages/{rev['folder']}/1.png").status_code == 200
    assert v.get(f"/files/{d['rev_id']}").status_code == 403
    assert v.get("/api/users").status_code == 403
    assert v.put("/api/me/password", json={"old": "first-pass-1", "new": "second-pass-1"}).status_code == 403
    for r in (part(v, part_no="X"), v.put(f"/api/parts/{pid}", json={}), save(v, pid, [ITEM], 0), drawing(v, no="Z"),
              new_rev(v, d["id"], "B"), v.put(f"/api/revs/{d['rev_id']}/current", json={}),
              v.put(f"/api/revs/{d['rev_id']}/balloons", json={"balloons": [], "version": 0}),
              v.post("/api/users", json={}), v.put("/api/users/1", json={})):
        assert r.status_code == 403


def test_editor_can_register_and_name_is_recorded(app, c):
    v = account(app, c, "editor")
    pid = part(v).json["id"]
    assert save(v, pid, [ITEM], 0, author="다른사람").status_code == 200
    h = c.get(f"/api/parts/{pid}").json["history"][0]
    assert h["author"] == "홍길동"
    assert v.get("/api/users").status_code == 403
    assert v.post("/api/users", json={"login": "x"}).status_code == 403


def test_role_change_and_stop_apply_immediately(app, c):
    v = account(app, c, "editor")
    u = next(u for u in c.get("/api/users").json if u["login"] == "user1")
    assert "password" not in u
    base = {"name": u["name"], "role": "viewer", "active": 1, "version": u["version"]}
    assert c.put(f"/api/users/{u['id']}", json=base).status_code == 200
    assert part(v).status_code == 403
    assert c.put(f"/api/users/{u['id']}", json=base | {"active": 0, "version": u["version"] + 1}).status_code == 200
    assert v.get("/api/parts").status_code == 401
    assert v.post("/api/login", json={"login": "user1", "password": "second-pass-1"}).status_code == 401


def test_admin_resets_password(app, c):
    v = account(app, c, "editor")
    u = next(u for u in c.get("/api/users").json if u["login"] == "user1")
    assert c.put(f"/api/users/{u['id']}", json=u | {"password": "reset-pass-1"}).status_code == 200
    assert v.get("/api/parts").status_code == 401
    assert v.post("/api/login", json={"login": "USER1", "password": "reset-pass-1"}).status_code == 200
    assert v.get("/api/state").json["user"]["must_change"] == 1


def test_last_admin_is_protected(c):
    u = c.get("/api/users").json[0]
    assert c.put(f"/api/users/{u['id']}", json=u | {"role": "viewer"}).status_code == 400
    assert c.put(f"/api/users/{u['id']}", json=u | {"active": 0}).status_code == 400


@pytest.mark.parametrize("bad", [{"login": ""}, {"login": "ADMIN"}, {"name": ""}, {"role": "root"}, {"password": "short"}])
def test_bad_account(c, bad):
    assert c.post("/api/users", json={"login": "u", "name": "n", "role": "viewer", "password": "first-pass-1"} | bad).status_code == 400


def test_password_change_needs_old_one(c):
    assert c.put("/api/me/password", json={"old": "wrong", "new": "second-pass-1"}).status_code == 400
    assert c.put("/api/me/password", json={"old": "test-pass-1", "new": "second-pass-1"}).status_code == 200
    assert c.get("/api/parts").status_code == 200


def test_cross_site_rejected(c):
    r = c.post("/api/parts", json={"part_no": "X", "name": "Y"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_setup_only_once(app):
    c = app.test_client()
    assert c.post("/api/setup", json=ADMIN | {"password": "short"}).status_code == 400
    assert c.post("/api/setup", json=ADMIN).status_code == 200
    assert c.post("/api/setup", json=ADMIN | {"login": "other"}).status_code == 403


def test_login_and_lockout(app, c):
    v = app.test_client()
    assert v.post("/api/login", json=ADMIN).status_code == 200
    for _ in range(5): assert v.post("/api/login", json=ADMIN | {"password": "no"}).status_code == 401
    assert v.post("/api/login", json=ADMIN).status_code == 429


def test_spec_change_is_recorded(c):
    pid = part(c).json["id"]
    v = save(c, pid, [ITEM], 0).json["version"]
    assert save(c, pid, [ITEM | {"upper": "532.7", "spec": "497.9~532.7"}], v, reason="").status_code == 400
    assert save(c, pid, [ITEM | {"upper": "532.7", "spec": "497.9~532.7"}], v, reason="F1 +3", std_rev="01").status_code == 200
    p = c.get(f"/api/parts/{pid}").json
    assert p["std_rev"] == "01"
    assert "529.7 → 532.7" in p["history"][0]["change"]


def test_concurrent_save_conflict(c):
    pid = part(c).json["id"]
    assert save(c, pid, [ITEM], 0).status_code == 200
    assert save(c, pid, [], 0).status_code == 409
    assert len(c.get(f"/api/parts/{pid}").json["items"]) == 1


@pytest.mark.parametrize("items", [
    [ITEM, ITEM], [ITEM | {"no": 0}], [ITEM | {"no": "x"}], [ITEM | {"name": ""}],
    [ITEM | {"lower": "9", "upper": "1"}], [ITEM | {"lower": "nan"}], [ITEM | {"lower": "약 3"}], [ITEM | {"upper": "532.7"}]])
def test_bad_items(c, items):
    pid = part(c).json["id"]
    assert save(c, pid, items, 0).status_code == 400


def test_balloons_and_new_revision(c):
    d = drawing(c).json
    pid = part(c, drawing_id=d["id"]).json["id"]
    save(c, pid, [ITEM], 0)
    b = [{"no": 1, "page": 1, "x": .25, "y": .5}]
    assert c.put(f"/api/revs/{d['rev_id']}/balloons", json={"balloons": b, "version": 0}).status_code == 200
    p = c.get(f"/api/parts/{pid}").json
    assert p["spec_checked"] and p["drawing"]["revs"][0]["balloons"] == b

    assert new_rev(c, d["id"], "B", copy="1", current="1").status_code == 200
    p = c.get(f"/api/parts/{pid}").json
    cur, old = p["drawing"]["revs"]
    assert (cur["rev"], cur["is_current"], old["is_current"]) == ("B", 1, 0)
    assert cur["balloons"] == b and not cur["balloons_ok"]
    assert not p["spec_checked"]
    save(c, pid, [ITEM], p["version"], reason="")
    p = c.get(f"/api/parts/{pid}").json
    assert p["spec_checked"] and "변경 없음" in p["history"][0]["change"]


def test_old_revision_can_be_added_without_becoming_current(c):
    d = drawing(c, rev="B").json
    assert new_rev(c, d["id"], "A").status_code == 200
    assert new_rev(c, d["id"], "A").status_code == 400
    revs = c.get("/api/drawings").json[0]["revs"]
    assert [r["rev"] for r in revs if r["is_current"]] == ["B"]


@pytest.mark.parametrize("b", [
    [{"no": 1, "page": 2, "x": .1, "y": .1}], [{"no": 1, "page": 1, "x": 2, "y": .1}],
    [{"no": 1, "page": 1, "x": .1, "y": .1}] * 2])
def test_bad_balloons(c, b):
    d = drawing(c).json
    assert c.put(f"/api/revs/{d['rev_id']}/balloons", json={"balloons": b, "version": 0}).status_code == 400


@pytest.mark.parametrize("data,name", [(b"broken", "a.pdf"), (b"broken", "a.png"), (b"x", "a.dwg"), (b"", "a.pdf")])
def test_bad_file_leaves_nothing(c, share, data, name):
    r = drawing(c, file=io.BytesIO(data), name=name)
    assert r.status_code == 400 and r.json["error"]
    assert c.get("/api/drawings").json == []
    assert list((share / "drawings").iterdir()) == []


def test_pdf_pages_and_original(c):
    b = io.BytesIO(); a = Image.new("RGB", (400, 300), "white")
    a.save(b, "PDF", save_all=True, append_images=[a]); raw = b.getvalue()
    r = drawing(c, file=io.BytesIO(raw), name="도면.pdf").json
    rev = c.get("/api/drawings").json[0]["revs"][0]
    assert rev["pages"] == 2
    assert c.get(f"/pages/{rev['folder']}/2.png").data[:4] == b"\x89PNG"
    assert c.get(f"/pages/{rev['folder']}/3.png").status_code == 404
    assert c.get("/pages/../1.png").status_code == 404
    assert c.get(f"/files/{r['rev_id']}").data == raw


def test_same_drawing_variants(c):
    d = drawing(c).json["id"]
    a = part(c, drawing_id=d).json["id"]; part(c, car_model="CK", drawing_id=d)
    assert [v["car_model"] for v in c.get(f"/api/parts/{a}").json["variants"]] == ["CK", "QL"]


# ── 네트워크 폴더 공유 ──
@pytest.fixture
def pc2(tmp_path, share, c):
    v = create_app(tmp_path / "pc2", share).test_client()
    assert v.post("/api/login", json=ADMIN).status_code == 200
    return v


def test_other_pc_sees_change_and_drawing(c, pc2):
    before = pc2.get("/api/state").json["version"]
    d = drawing(c).json
    pid = part(c, drawing_id=d["id"]).json["id"]
    p = pc2.get(f"/api/parts/{pid}").json
    assert p["name"] == "압축 스프링"
    assert pc2.get(f"/pages/{p['drawing']['revs'][0]['folder']}/1.png").status_code == 200
    assert pc2.get("/api/state").json["version"] > before


def test_simultaneous_saves_from_many_pcs_all_survive(tmp_path, share, c):
    errors = []

    def work(n):
        try:
            v = create_app(tmp_path / f"w{n}", share).test_client()
            assert v.post("/api/login", json=ADMIN).status_code == 200
            for i in range(4):
                r = part(v, part_no=f"P{n}-{i}")
                assert r.status_code == 200, r.json
        except BaseException as e:
            errors.append(e)
    ts = [threading.Thread(target=work, args=(n,)) for n in range(6)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert errors == []
    got = c.get("/api/parts").json
    assert len(got) == 24 and len({p["id"] for p in got}) == 24


def test_two_pcs_upload_drawings_together(c, pc2):
    out = []
    ts = [threading.Thread(target=lambda v=v, n=n: out.append(drawing(v, no=n).status_code)) for v, n in ((c, "D-1"), (pc2, "D-2"))]
    [t.start() for t in ts]; [t.join() for t in ts]
    ds = c.get("/api/drawings").json
    assert out == [200, 200] and len({d["revs"][0]["folder"] for d in ds}) == 2


def test_same_record_edited_on_two_pcs(c, pc2):
    d = drawing(c).json
    pid = part(c, drawing_id=d["id"]).json["id"]
    meta = {"part_no": "12345-67890", "name": "이름1", "car_model": "QL", "drawing_id": d["id"], "version": 0}
    b = [{"no": 1, "page": 1, "x": .1, "y": .1}]
    assert c.put(f"/api/parts/{pid}", json=meta).status_code == 200
    assert pc2.put(f"/api/parts/{pid}", json=meta | {"name": "이름2"}).status_code == 409
    assert c.put(f"/api/revs/{d['rev_id']}/balloons", json={"balloons": b, "version": 0}).status_code == 200
    assert pc2.put(f"/api/revs/{d['rev_id']}/balloons", json={"balloons": [], "version": 0}).status_code == 409


def test_unfinished_version_is_ignored(c, share, pc2):
    part(c)
    n = max(int(f.stem[1:]) for f in (share / "versions").glob("v*.json"))
    (share / "versions" / f"v{n + 1:08d}.json").write_text("{")   # 저장 도중 꺼진 PC
    assert len(pc2.get("/api/parts").json) == 1
    assert part(pc2, part_no="X").status_code == 200
    assert len(c.get("/api/parts").json) == 2


def test_disconnected_folder_shows_error_not_old_data(c, share):
    part(c)
    share.rename(share.with_name("gone"))
    r = c.get("/api/parts")
    assert r.status_code == 503 and "네트워크 폴더" in r.json["error"]
    assert c.get("/api/state").json["connected"] is False
    share.with_name("gone").rename(share)
    assert len(c.get("/api/parts").json) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="Windows는 chmod로 폴더 쓰기를 막을 수 없음")
def test_reader_without_write_permission(c, share, tmp_path):
    part(c)
    dirs = [share, *(p for p in share.rglob("*") if p.is_dir())]
    [p.chmod(0o555) for p in dirs]
    try:
        v = create_app(tmp_path / "reader", share).test_client()
        assert len(v.get("/api/parts").json) == 1
        v.post("/api/login", json=ADMIN)
        r = part(v, part_no="X")
        assert r.status_code == 403 and "쓰기 권한" in r.json["error"]
    finally:
        [p.chmod(0o755) for p in dirs]


def test_connect_flow(tmp_path):
    folder = tmp_path / "net"; folder.mkdir(); (folder / "남의파일.txt").write_text("x")
    v = create_app(tmp_path / "a").test_client()
    assert v.get("/api/state").json["connected"] is False
    assert v.get("/api/parts").status_code == 503
    assert v.post("/api/connect", json={"path": str(folder)}).json == {"need_create": True}
    assert not (folder / "검사기준서_데이터").exists()
    assert v.post("/api/connect", json={"path": str(folder), "create": True}).json["ok"]
    assert (folder / "남의파일.txt").read_text() == "x"
    w = create_app(tmp_path / "b").test_client()
    assert w.post("/api/connect", json={"path": f'"{folder}"'}).json["ok"]
    assert w.get("/api/parts").status_code == 401 and w.get("/api/state").json["needs_setup"]
    assert create_app(tmp_path / "b").test_client().get("/api/state").json["connected"]


@pytest.mark.parametrize("path", ["", "relative/dir", "/없는/폴더"])
def test_connect_rejects_bad_path(tmp_path, path):
    v = create_app(tmp_path / "a").test_client()
    assert v.post("/api/connect", json={"path": path}).status_code == 400


def test_connect_rejects_sync_folder(tmp_path):
    f = tmp_path / "OneDrive - 회사"; f.mkdir()
    v = create_app(tmp_path / "a").test_client()
    r = v.post("/api/connect", json={"path": str(f), "create": True})
    assert r.status_code == 400 and "동기화" in r.json["error"]


def test_admin_reset_ends_old_sessions(c, share, tmp_path):
    part(c)
    Store(share, tmp_path / "admin").reset_admin()
    assert c.get("/api/parts").status_code == 401
    assert c.get("/api/state").json["needs_setup"]
    assert c.post("/api/setup", json=ADMIN).status_code == 200
    assert len(c.get("/api/parts").json) == 1


def test_old_versions_are_pruned_but_daily_backup_kept(c, share, monkeypatch):
    monkeypatch.setattr("db.KEEP", 5)
    for i in range(9): part(c, part_no=f"N{i}")
    assert len(list((share / "versions").glob("v*.json"))) == 5
    assert len(list((share / "versions").glob("*.db"))) == 5
    assert len(list((share / "backup").glob("*.db"))) == 1
    assert len(c.get("/api/parts").json) == 9


# ── 넘버링 도면 ──
def number(c, rid, balloons, version, reason=""):
    return c.put(f"/api/revs/{rid}/balloons", json={"balloons": balloons, "version": version, "reason": reason})


B1, B2 = {"no": 1, "page": 1, "x": .25, "y": .5}, {"no": 2, "page": 1, "x": .5, "y": .5}


def test_numbered_drawing_has_own_revisions(c):
    rid = drawing(c).json["rev_id"]
    rev = lambda: c.get("/api/drawings").json[0]["revs"][0]
    assert rev()["numberings"] == []
    assert number(c, rid, [B1], 0).status_code == 200
    assert number(c, rid, [B1 | {"x": .3}, B2], 1).status_code == 400            # 사유 없음
    assert number(c, rid, [B1 | {"x": .3}, B2], 1, "치수 추가").status_code == 200
    assert number(c, rid, [B1 | {"x": .3}, B2], 2, "그대로").status_code == 400   # 바뀐 것 없음
    new, old = rev()["numberings"]
    assert (new["num"], new["count"], new["reason"], new["author"]) == (1, 2, "치수 추가", "관리자")
    assert "추가: 2번" in new["change"] and "이동: 1번" in new["change"]
    assert (old["num"], old["count"]) == (0, 1)
    assert c.get(f"/api/numbered/{rid}/0").json["balloons"] == [B1]
    assert len(c.get(f"/api/numbered/{rid}/1").json["balloons"]) == 2
    assert c.get(f"/api/numbered/{rid}/9").status_code == 404


def test_renumbering_and_removal_are_described(c):
    rid = drawing(c).json["rev_id"]
    number(c, rid, [B1, B2], 0)
    assert number(c, rid, [B1], 1, "불필요").status_code == 200
    assert c.get("/api/drawings").json[0]["revs"][0]["numberings"][0]["change"] == "삭제: 2번"


def test_copied_numbers_are_not_issued_until_confirmed(c):
    d = drawing(c).json
    number(c, d["rev_id"], [B1], 0)
    r = new_rev(c, d["id"], "B", copy="1", current="1").json["rev_id"]
    assert c.get("/api/drawings").json[0]["revs"][0]["numberings"] == []
    assert c.get(f"/numbered/{r}/0.pdf").status_code == 404
    assert number(c, r, [B1], 0).status_code == 200      # 위치 그대로 확인
    assert c.get("/api/drawings").json[0]["revs"][0]["numberings"][0]["num"] == 0


def test_numbered_pdf_for_viewer_and_original_untouched(app, c):
    import pypdfium2 as pdfium
    b = io.BytesIO(); a = Image.new("RGB", (800, 600), "white")
    a.save(b, "PDF", save_all=True, append_images=[a]); raw = b.getvalue()
    d = drawing(c, no="도면-1", file=io.BytesIO(raw), name="a.pdf").json
    number(c, d["rev_id"], [B1, B2 | {"page": 2}], 0)
    v = account(app, c, "viewer")
    r = v.get(f"/numbered/{d['rev_id']}/0.pdf")
    assert r.status_code == 200 and r.data[:4] == b"%PDF"
    pdf = pdfium.PdfDocument(r.data)
    assert len(pdf) == 2
    im = pdf[0].render(scale=1).to_pil().convert("RGB")
    x, y = int(im.width * .25), int(im.height * .5)
    near = im.crop((x - 25, y - 25, x + 25, y + 25))
    assert any(p[0] > 150 and p[1] < 90 for p in near.get_flattened_data())   # 1번 자리에 빨간 표시
    far = im.crop((int(im.width * .5) - 25, y - 25, int(im.width * .5) + 25, y + 25))
    assert not any(p[0] > 150 and p[1] < 90 for p in far.get_flattened_data())   # 2번은 다음 쪽
    assert c.get(f"/files/{d['rev_id']}").data == raw
    assert v.get(f"/files/{d['rev_id']}").status_code == 403


def test_viewer_does_not_get_original_filename(app, c):
    drawing(c, name="비밀.png")
    v = account(app, c, "viewer")
    assert "비밀" not in v.get("/api/drawings").get_data(as_text=True)


# ── 도면의 적용 품번·차종 ──
def drawing_for(c, parts, no="D-9"):
    import json
    return c.post("/api/drawings", data={"drawing_no": no, "rev": "A", "file": (img(), "a.png"), "parts": json.dumps(parts)})


def test_drawing_registers_one_part_per_row(c):
    r = drawing_for(c, [{"part_no": "P-1", "name": "스프링", "car_model": "QL, CK,QL"}, {"part_no": "P-2", "name": "스프링", "car_model": ""}])
    assert r.status_code == 200, r.json
    d = c.get("/api/drawings").json[0]
    assert d["title"] == "스프링"
    assert [(p["part_no"], p["car_model"]) for p in d["parts"]] == [("P-2", ""), ("P-1", "QL, CK")]
    assert number(c, r.json["rev_id"], [B1], 0).status_code == 200
    n = c.get(f"/api/numbered/{r.json['rev_id']}/0").json
    assert {p["car_model"] for p in n["parts"]} == {"", "QL, CK"}


def test_drawing_links_existing_part_without_drawing(c):
    pid = part(c, part_no="P-1").json["id"]
    assert drawing_for(c, [{"part_no": "P-1", "name": "압축 스프링", "car_model": "QL"}]).status_code == 200
    assert c.get(f"/api/parts/{pid}").json["drawing"]["drawing_no"] == "D-9"
    assert len(c.get("/api/parts").json) == 1


@pytest.mark.parametrize("parts", [
    [{"part_no": "", "name": "스프링", "car_model": "QL"}], [{"part_no": "P-1", "name": "", "car_model": "QL"}],
    [{"part_no": "USED", "name": "x", "car_model": "QL"}], "깨진 값", [1]])
def test_bad_parts_leave_no_drawing(c, share, parts):
    first = drawing(c, no="FIRST").json["id"]
    part(c, part_no="USED", drawing_id=first)
    before = len(list((share / "drawings").iterdir()))
    assert drawing_for(c, parts).status_code == 400
    assert [d["drawing_no"] for d in c.get("/api/drawings").json] == ["FIRST"]
    assert len(list((share / "drawings").iterdir())) == before


# ── TIF 도면 ──
def page_image(c, page=1):
    folder = c.get("/api/drawings").json[0]["revs"][0]["folder"]
    return Image.open(io.BytesIO(c.get(f"/pages/{folder}/{page}.png").data)).convert("L")


def tif(*pages, **kw):
    b = io.BytesIO(); pages[0].save(b, "TIFF", save_all=True, append_images=pages[1:], **kw); b.seek(0)
    return b


def scan(size=(900, 600), box=(100, 100, 300, 200)):
    im = Image.new("1", size, 1); im.paste(0, box)
    return im


@pytest.mark.parametrize("name", ["스캔.tif", "SCAN.TIFF"])
def test_multipage_bilevel_tif(c, name):
    b = tif(scan(), scan(box=(600, 400, 800, 500)), compression="group4"); raw = b.getvalue()
    r = drawing(c, file=b, name=name)
    assert r.status_code == 200, r.json
    assert c.get("/api/drawings").json[0]["revs"][0]["pages"] == 2
    one, two = page_image(c, 1), page_image(c, 2)
    assert (one.getpixel((200, 150)), one.getpixel((700, 450))) == (0, 255)
    assert (two.getpixel((200, 150)), two.getpixel((700, 450))) == (255, 0)
    assert c.get(f"/files/{r.json['rev_id']}").data == raw
    assert number(c, r.json["rev_id"], [B1 | {"page": 2}], 0).status_code == 200
    assert c.get(f"/numbered/{r.json['rev_id']}/0.pdf").data[:4] == b"%PDF"


def test_large_scan_keeps_thin_lines_dark(c):
    im = scan((13200, 9300), (6600, 0, 6602, 9300))   # A0급 스캔의 2픽셀 세로선
    assert drawing(c, file=tif(im, compression="group4"), name="a.tif").status_code == 200
    out = page_image(c)
    assert max(out.size) == 4000
    assert min(out.crop((1990, 1000, 2010, 1001)).get_flattened_data()) < 60
    assert out.getpixel((500, 500)) == 255


@pytest.mark.parametrize("mode,white,black", [("I;16", 65535, 0), ("CMYK", (0, 0, 0, 0), (0, 0, 0, 255)), ("L", 255, 0), ("RGBA", (0, 0, 0, 0), (0, 0, 0, 255))])
def test_tif_color_modes(c, mode, white, black):
    im = Image.new(mode, (400, 300), white); im.paste(black, (100, 100, 200, 200))
    assert drawing(c, file=tif(im), name="a.tif").status_code == 200
    out = page_image(c)
    assert out.getpixel((20, 20)) > 245 and out.getpixel((150, 150)) < 40


@pytest.mark.parametrize("pages", [1, 2])
def test_rotated_tif_is_upright(c, pages):
    im = Image.new("L", (400, 300), 255); im.paste(0, (0, 0, 80, 60))   # 왼쪽 위 표시 → 시계 방향 90도 → 오른쪽 위
    assert drawing(c, file=tif(*[im] * pages, tiffinfo={274: 6}), name="a.tif").status_code == 200
    for n in range(1, pages + 1):
        out = page_image(c, n)
        assert out.size == (300, 400)
        assert (out.getpixel((280, 20)), out.getpixel((20, 20)), out.getpixel((280, 380))) == (0, 255, 255)


def test_rotated_jpg_is_upright(c):
    im = Image.new("L", (400, 300), 255); im.paste(0, (0, 0, 80, 60))
    exif = Image.Exif(); exif[274] = 6
    b = io.BytesIO(); im.save(b, "JPEG", exif=exif); b.seek(0)
    assert drawing(c, file=b, name="a.jpg").status_code == 200
    out = page_image(c)
    assert out.size == (300, 400) and out.getpixel((280, 20)) < 40 and out.getpixel((20, 20)) > 215


def test_too_many_or_broken_tif_rejected(c, share):
    many = tif(*[Image.new("1", (20, 20), 1)] * 31)
    assert "30" in drawing(c, file=many, name="a.tif").json["error"]
    cut = tif(Image.effect_noise((600, 600), 90)).getvalue()[:5000]
    assert drawing(c, file=io.BytesIO(cut), name="a.tif").status_code == 400
    assert list((share / "drawings").iterdir()) == []


# ── 회사 로고 ──
def logo_file(size=(2400, 600), mode="RGBA", fmt="PNG"):
    b = io.BytesIO(); Image.new(mode, size, (0, 60, 200, 255)[:len(mode)]).save(b, fmt); b.seek(0)
    return b


def put_logo(c, f=None, name="로고.png"):
    return c.put("/api/logo", data={"file": (f or logo_file(), name)})


def test_logo_is_shared_and_visible_before_login(app, c):
    state = lambda x: x.get("/api/state").json["logo"]
    assert state(c) is None
    assert put_logo(c).status_code == 200
    guest = app.test_client()
    url = f"/logo/{state(guest)}.png"
    im = Image.open(io.BytesIO(guest.get(url).data))
    assert im.size == (1200, 300) and im.mode == "RGBA"
    assert put_logo(c, logo_file((100, 50), "RGB", "JPEG"), "a.jpg").status_code == 200
    assert guest.get(url).status_code == 404            # 예전 로고 주소
    assert c.delete("/api/logo").status_code == 200
    assert state(guest) is None


def test_logo_route_does_not_expose_drawings(app, c):
    drawing(c); put_logo(c)
    folder = c.get("/api/drawings").json[0]["revs"][0]["folder"]
    assert app.test_client().get(f"/logo/{folder}.png").status_code == 404


def test_only_admin_changes_logo(app, c):
    e = account(app, c, "editor")
    assert put_logo(e).status_code == 403
    assert e.delete("/api/logo").status_code == 403


def test_bad_logo_rejected_and_old_kept(c, share):
    put_logo(c); before = c.get("/api/state").json["logo"]; n = len(list((share / "drawings").iterdir()))
    for f, name in ((io.BytesIO(b"x"), "a.png"), (io.BytesIO(b"<svg/>"), "a.svg")):
        r = put_logo(c, f, name)
        assert r.status_code == 400 and "PNG" in r.json["error"]
    assert c.put("/api/logo", data={}).status_code == 400
    assert c.get("/api/state").json["logo"] == before
    assert len(list((share / "drawings").iterdir())) == n


def test_logo_works_with_data_made_by_v1_0_0(app, c, share, tmp_path):
    import db
    st = db.Store(share, tmp_path / "old"); base, tmp = st.checkout()
    con = db.connect(tmp); [con.execute(f"DROP TABLE IF EXISTS {t}") for t in ("settings", "signatures", "signs")]; con.commit(); con.close(); st.publish(base, tmp)
    assert c.get("/api/state").json["logo"] is None
    assert c.get("/api/state").json["connected"] is True
    rid = drawing(c).json["rev_id"]; number(c, rid, [B1], 0)
    assert c.get(f"/numbered/{rid}/0.pdf").status_code == 200
    assert put_logo(c).status_code == 200
    assert c.get("/api/state").json["logo"]


def test_logo_on_numbered_pdf(c):
    import pypdfium2 as pdfium
    rid = drawing(c, file=img(size=(1600, 1200))).json["rev_id"]; number(c, rid, [B1], 0)
    def corner():
        im = pdfium.PdfDocument(c.get(f"/numbered/{rid}/0.pdf").data)[0].render(scale=1).to_pil().convert("RGB")
        px = im.crop((int(im.width * .8), int(im.height * .96), im.width, im.height)).get_flattened_data()
        return sum(p[2] > 150 and p[0] < 60 for p in px)
    assert corner() == 0
    put_logo(c)
    assert corner() > 50


# ── 결재란·서명 ──
def sign_image(c):
    im = Image.new("RGB", (800, 400), "white"); im.paste((0, 0, 0), (300, 150, 500, 250))
    b = io.BytesIO(); im.save(b, "PNG"); b.seek(0)
    return c.put("/api/me/signature", data={"file": (b, "서명.png")})


def ready(c):
    """결재할 수 있는 기준서를 만든다."""
    d = drawing(c).json
    number(c, d["rev_id"], [B1], 0)
    pid = part(c, drawing_id=d["id"]).json["id"]
    r = c.put(f"/api/parts/{pid}/items", json={"items": [{"no": 1, "name": "길이", "spec": "10"}], "version": 0, "reason": "제정"})
    assert r.status_code == 200, r.json
    return pid, d


def get(c, pid): return c.get(f"/api/parts/{pid}").json


def sign(c, pid, slot="작성", on=True, stamp=None):
    return c.put(f"/api/parts/{pid}/sign", json={"slot": slot, "on": on, "stamp": stamp or get(c, pid)["stamp"]})


def signed(c, pid): return {a["slot"]: a.get("name") for a in get(c, pid)["approvals"]}


def test_sign_and_show_to_viewer(app, c):
    pid, _ = ready(c)
    assert signed(c, pid) == {"작성": None, "검토": None, "승인": None}
    r = sign(c, pid)
    assert r.status_code == 400 and "서명" in r.json["error"]          # 서명을 등록하기 전
    assert sign_image(c).status_code == 200
    assert sign(c, pid).status_code == 200
    v = account(app, c, "viewer")
    assert signed(v, pid) == {"작성": ADMIN["name"], "검토": None, "승인": None}
    folder = get(v, pid)["approvals"][0]["folder"]
    im = Image.open(io.BytesIO(v.get(f"/sign/{folder}.png").data))
    assert im.width < 300 and im.height < 200                           # 둘레의 빈 여백은 잘라낸다
    assert app.test_client().get(f"/sign/{folder}.png").status_code == 401
    assert "결재" in get(c, pid)["history"][0]["change"]


def test_signature_drops_when_content_changes(c):
    pid, d = ready(c); sign_image(c); sign(c, pid)
    p = get(c, pid)
    assert c.put(f"/api/parts/{pid}/items", json={"items": [{"no": 1, "name": "길이", "spec": "11"}], "version": p["version"], "reason": "변경"}).status_code == 200
    assert signed(c, pid)["작성"] is None
    sign(c, pid); assert signed(c, pid)["작성"]
    assert number(c, d["rev_id"], [{**B1, "x": .9}], 1, "이동").status_code == 200
    assert signed(c, pid)["작성"] is None


def test_cannot_sign_content_changed_after_viewing(c):
    pid, _ = ready(c); sign_image(c); old = get(c, pid)["stamp"]
    c.put(f"/api/parts/{pid}/items", json={"items": [{"no": 1, "name": "길이", "spec": "12"}], "version": get(c, pid)["version"], "reason": "변경"})
    assert sign(c, pid, stamp=old).status_code == 409


def test_cannot_sign_unchecked_spec(c):
    pid, d = ready(c); sign_image(c)
    r = c.post(f"/api/drawings/{d['id']}/revs", data={"rev": "B", "current": "1", "file": (img(), "b.png")})
    assert r.status_code == 200, r.json
    assert sign(c, pid).status_code == 400


def test_only_own_signature(app, c):
    pid, _ = ready(c); sign_image(c); sign(c, pid)
    e = account(app, c, "editor"); sign_image(e)
    assert sign(e, pid).status_code == 403                              # 다른 사람의 서명을 덮어쓸 수 없다
    assert sign(e, pid, on=False).status_code == 403
    assert sign(e, pid, "검토").status_code == 200
    assert sign(c, pid, "검토", on=False).status_code == 200            # 관리자는 취소할 수 있다
    assert signed(c, pid) == {"작성": ADMIN["name"], "검토": None, "승인": None}
    v = account(app, c, "viewer", "user2")
    assert sign(v, pid, "승인").status_code == 403 and sign_image(v).status_code == 403


def test_new_signature_image_keeps_signed_documents(c):
    pid, _ = ready(c); sign_image(c); sign(c, pid)
    before = get(c, pid)["approvals"][0]["folder"]
    sign_image(c)
    assert get(c, pid)["approvals"][0]["folder"] == before
    assert c.get("/api/settings").json["signature"] != before
    assert c.delete("/api/me/signature").status_code == 200
    assert c.get(f"/sign/{before}.png").status_code == 200


def test_print_settings(app, c):
    assert c.get("/api/settings").json == {"slots": ["작성", "검토", "승인"], "paper": "A4", "orient": "portrait", "majors": ["외관", "재질", "기타"], "signature": None}
    good = {"slots": ["담당", "팀장"], "paper": "A3", "orient": "landscape"}
    assert c.put("/api/settings", json=good).status_code == 200
    e = account(app, c, "editor")
    assert e.get("/api/settings").json == {**good, "majors": ["외관", "재질", "기타"], "signature": None}
    assert e.put("/api/settings", json=good).status_code == 403
    for bad in ({"slots": ["가", "가"]}, {"slots": [str(i) for i in range(7)]}, {"slots": ["가" * 11]}, {"slots": "가"}, {"paper": "B5"}, {"orient": "x"}):
        assert c.put("/api/settings", json={**good, **bad}).status_code == 400, bad
    assert c.put("/api/settings", json={**good, "slots": []}).status_code == 200   # 결재란을 쓰지 않음


def test_approvals_work_with_data_made_by_v1_0_0(c, share, tmp_path):
    import db
    pid, _ = ready(c)
    st = db.Store(share, tmp_path / "old"); base, tmp = st.checkout(); con = db.connect(tmp)
    for t in ("settings", "signatures", "signs"):
        con.execute(f"DROP TABLE {t}")
    con.commit(); con.close(); st.publish(base, tmp)
    assert signed(c, pid)["작성"] is None and c.get("/api/settings").json["paper"] == "A4"
    assert sign_image(c).status_code == 200 and sign(c, pid).status_code == 200


def test_new_admin_does_not_inherit_signature(app, c, share, tmp_path):
    import db
    sign_image(c)
    db.Store(share, tmp_path / "r").reset_admin()
    n = app.test_client(); assert n.post("/api/setup", json=ADMIN).status_code == 200
    assert n.get("/api/settings").json["signature"] is None


# ── 대분류·소분류, 밀시트 기준 ──
LOOK = {"major": "외관", "minor": "표면", "name": "흠", "spec": "없을 것", "gauge": "육안"}
COLOR = {"major": "외관", "minor": "색상", "name": "도장 색상", "spec": "한도견본과 같을 것"}
MILL = {"major": "재질", "minor": "밀시트", "name": "화학성분", "spec": "밀시트 기준 만족"}


def put_spec(c, pid, items=None, checks=None, reason="변경"):
    p = get(c, pid); d = {"items": items if items is not None else p["items"], "version": p["version"], "reason": reason}
    return c.put(f"/api/parts/{pid}/items", json=d if checks is None else {**d, "checks": checks})


def labels(p): return [(x["label"], x["minor"], x["name"]) for x in p["checks"]]


def test_checks_are_grouped_and_numbered_apart_from_drawing(c):
    pid, _ = ready(c)
    r = put_spec(c, pid, [{"no": 1, "name": "자유장", "spec": "10", "minor": "길이"}], [LOOK, MILL, COLOR])
    assert r.status_code == 200, r.json
    p = get(c, pid)
    assert labels(p) == [("외관-1", "표면", "흠"), ("외관-2", "색상", "도장 색상"), ("재질-1", "밀시트", "화학성분")]
    assert [(i["no"], i["minor"]) for i in p["items"]] == [(1, "길이")]
    assert "외관 추가: 흠 없을 것" in p["history"][0]["change"]
    n = p["version"]
    assert put_spec(c, pid, checks=[{**LOOK, "spec": "깊이 0.1 이하"}, MILL]).status_code == 200
    change = get(c, pid)["history"][0]["change"]
    assert "외관 '흠' 규격: 없을 것 → 깊이 0.1 이하" in change and "외관 삭제: 도장 색상" in change and get(c, pid)["version"] == n + 1


def test_bad_checks_rejected(c):
    pid, _ = ready(c)
    for bad in ([{**LOOK, "major": "없는분류"}], [{**LOOK, "major": "DIM'S"}], [{**LOOK, "name": ""}], [LOOK, LOOK],
                [{**LOOK, "lower": "가"}], [{**LOOK, "lower": "2", "upper": "1"}], "x", ["x"]):
        assert put_spec(c, pid, checks=bad).status_code == 400, bad
    assert get(c, pid)["checks"] == []


def test_program_v1_0_2_does_not_erase_checks(c):
    pid, _ = ready(c)
    put_spec(c, pid, [{"no": 1, "name": "자유장", "minor": "길이"}], [LOOK])
    p = get(c, pid)       # 예전 프로그램은 minor와 checks를 모르고 items만 보낸다
    r = c.put(f"/api/parts/{pid}/items", json={"items": [{"no": 1, "name": "자유장", "spec": "11"}], "version": p["version"], "reason": "변경"})
    assert r.status_code == 200
    p = get(c, pid)
    assert labels(p) == [("외관-1", "표면", "흠")] and p["items"][0]["minor"] == "길이"


def test_part_without_drawing_can_have_only_checks_and_be_signed(c):
    pid = part(c).json["id"]; sign_image(c)
    assert sign(c, pid).status_code == 400
    assert put_spec(c, pid, [], [LOOK], "제정").status_code == 200
    assert sign(c, pid).status_code == 200


def test_majors_setting(app, c):
    base = {"slots": ["작성"], "paper": "A4", "orient": "portrait"}
    assert c.get("/api/settings").json["majors"] == ["외관", "재질", "기타"]
    pid, _ = ready(c); put_spec(c, pid, checks=[LOOK])
    assert c.put("/api/settings", json={**base, "majors": ["포장", "재질"]}).status_code == 200
    p = get(c, pid)
    assert p["majors"] == ["포장", "재질", "외관"]             # 이미 쓰는 분류는 설정에서 빼도 남는다
    assert put_spec(c, pid, checks=[LOOK, {**LOOK, "major": "포장"}]).status_code == 200
    for bad in (["DIM'S"], ["가", "가"], ["가" * 11], [str(i) for i in range(9)], "x"):
        assert c.put("/api/settings", json={**base, "majors": bad}).status_code == 400, bad
    assert c.put("/api/settings", json=base).status_code == 200    # 보내지 않으면 그대로 둔다
    assert c.get("/api/settings").json["majors"] == ["포장", "재질"]


ROWS = [{"grp": "화학성분", "name": "C", "unit": "%", "lower": "0.1", "upper": "0.2"}, {"grp": "기계적 성질", "name": "인장강도", "unit": "MPa", "lower": "500"}]


def material(c, **kw):
    return c.post("/api/materials", json={"name": "시험재질", "spec_no": "규격-1", "rev": "00", "rows": ROWS} | kw)


def edit_part(c, pid, **kw):
    p = get(c, pid)
    return c.put(f"/api/parts/{pid}", json={k: p[k] for k in ("part_no", "name", "car_model", "drawing_id", "safety", "status", "note", "version")} | kw)


def test_material_standard_is_shared_by_parts(app, c):
    r = material(c); assert r.status_code == 200, r.json
    mid = r.json["id"]
    a = part(c, material_id=mid).json["id"]; b = part(c, car_model="CK").json["id"]
    assert get(c, b)["material"] is None
    assert edit_part(c, b, material_id=mid).status_code == 200
    assert "밀시트 기준: (없음) → 시험재질" in get(c, b)["history"][0]["change"]
    assert edit_part(c, b, note="예전 프로그램").status_code == 200    # material_id를 모르는 v1.0.2가 저장해도 연결은 남는다
    v = account(app, c, "viewer")
    for pid in (a, b):
        m = get(v, pid)["material"]
        assert (m["name"], m["spec_no"], m["rev"]) == ("시험재질", "규격-1", "00")
        assert [(x["grp"], x["name"], x["lower"], x["upper"]) for x in m["rows"]] == [("화학성분", "C", "0.1", "0.2"), ("기계적 성질", "인장강도", "500", "")]
    m = v.get("/api/materials").json[0]
    assert len(m["parts"]) == 2
    assert v.post("/api/materials", json={}).status_code == 403
    assert edit_part(c, b, material_id="").status_code == 200 and get(c, b)["material"] is None


def test_material_revision_history_and_signature(c):
    mid = material(c).json["id"]
    pid, _ = ready(c); edit_part(c, pid, material_id=mid); sign_image(c); assert sign(c, pid).status_code == 200
    new = [{**ROWS[0], "upper": "0.25"}, ROWS[1]]
    d = {"name": "시험재질", "spec_no": "규격-1", "rev": "01", "rows": new, "version": 0}
    assert c.put(f"/api/materials/{mid}", json=d).status_code == 400                       # 사유 없음
    assert signed(c, pid)["작성"]
    assert c.put(f"/api/materials/{mid}", json={**d, "reason": "규격 개정"}).status_code == 200
    h = c.get("/api/materials").json[0]["history"][0]
    assert h["reason"] == "규격 개정" and "C 상한: 0.2 → 0.25" in h["change"] and h["author"] == ADMIN["name"]
    assert signed(c, pid)["작성"] is None                                                  # 기준이 바뀌면 다시 결재
    assert c.put(f"/api/materials/{mid}", json={**d, "reason": "x"}).status_code == 409


def test_bad_material_rejected(c):
    assert material(c).status_code == 200
    assert material(c).status_code == 400                                                  # 같은 이름
    for bad in ({"name": ""}, {"rows": []}, {"rows": [{**ROWS[0], "name": ""}]}, {"rows": [ROWS[0], ROWS[0]]}, {"rows": "x"},
                {"rows": [{**ROWS[0], "lower": "가"}]}, {"rows": [{**ROWS[0], "lower": "3"}]}, {"rows": [{"grp": "화학성분", "name": "C"}]}):
        assert material(c, **({"name": "다른재질"} | bad)).status_code == 400, bad
    assert part(c, material_id=99).status_code == 400


def test_categories_work_with_data_made_by_v1_0_2(c, share, tmp_path):
    import db
    pid, _ = ready(c)
    st = db.Store(share, tmp_path / "old"); base, tmp = st.checkout(); con = db.connect(tmp)
    for t in ("part_material", "material_history", "material_rows", "materials", "checks", "item_minors"):
        con.execute(f"DROP TABLE {t}")
    con.commit(); con.close(); st.publish(base, tmp)
    p = get(c, pid)
    assert p["checks"] == [] and p["material"] is None and p["items"][0]["minor"] == "" and c.get("/api/materials").json == []
    assert put_spec(c, pid, checks=[LOOK]).status_code == 200 and material(c).status_code == 200


def test_signature_made_by_v1_0_2_stays_valid(c, share, tmp_path):
    pid, d = ready(c); sign_image(c); sign(c, pid)
    p = get(c, pid); r = p["drawing"]["revs"][0]
    assert p["stamp"] == f"{p['version']}.{r['id']}.{r['version']}"


def test_version_is_shown_before_connecting(tmp_path):
    import core
    s = create_app(tmp_path / "x").test_client().get("/api/state").json
    assert s["app"] == core.VERSION == "개발판" and not s["connected"]


# ── 일상점검 여부 ──
def daily(p): return {str(x.get("no") or x["label"]): (x["supplier"], x["own"]) for x in p["items"] + p["checks"]}


def test_daily_check_flags(app, c):
    pid, _ = ready(c)
    assert daily(get(c, pid)) == {"1": (False, False)}
    item = {"no": 1, "name": "길이", "spec": "10"}
    assert put_spec(c, pid, [{**item, "supplier": True, "own": False}], [{**LOOK, "supplier": True, "own": True}, MILL]).status_code == 200
    p = get(account(app, c, "viewer"), pid)
    assert daily(p) == {"1": (True, False), "외관-1": (True, True), "재질-1": (False, False)}
    assert "1번 협력사 일상점검: 아니오 → 예" in p["history"][0]["change"]
    assert put_spec(c, pid, [{**item, "supplier": False, "own": True}], [MILL, {**LOOK, "supplier": False, "own": True}]).status_code == 200
    p = get(c, pid); change = p["history"][0]["change"]
    assert daily(p) == {"1": (False, True), "외관-1": (False, True), "재질-1": (False, False)}
    assert "1번 당사 일상점검: 아니오 → 예" in change and "외관 '흠' 협력사 일상점검: 예 → 아니오" in change
    assert put_spec(c, pid, [{**item, "supplier": "예"}]).status_code == 400


def test_older_program_keeps_daily_flags(c):
    pid, _ = ready(c); item = {"no": 1, "name": "길이", "spec": "10"}
    put_spec(c, pid, [{**item, "supplier": True, "own": True}], [{**LOOK, "supplier": True, "own": False}])
    assert put_spec(c, pid, [{**item, "spec": "11"}], [COLOR, LOOK]).status_code == 200     # v1.0.4는 이 값을 모른다
    assert daily(get(c, pid)) == {"1": (True, True), "외관-1": (False, False), "외관-2": (True, False)}
    assert put_spec(c, pid, [item], []).status_code == 200
    put_spec(c, pid, [item], [LOOK])                                                      # 지웠다가 다시 넣으면 체크는 비어 있다
    assert daily(get(c, pid))["외관-1"] == (False, False)


def test_daily_flags_change_drops_signature(c):
    pid, _ = ready(c); sign_image(c); sign(c, pid)
    assert put_spec(c, pid, [{"no": 1, "name": "길이", "spec": "10", "own": True}]).status_code == 200
    assert signed(c, pid)["작성"] is None


def test_daily_flags_with_data_made_before(c, share, tmp_path):
    import db
    pid, _ = ready(c)
    st = db.Store(share, tmp_path / "old"); base, tmp = st.checkout(); con = db.connect(tmp)
    con.execute("DROP TABLE daily"); con.commit(); con.close(); st.publish(base, tmp)
    assert daily(get(c, pid)) == {"1": (False, False)}


# ── 한 기준서에 여러 차종 (캐리어오버) ──
def cars_of(c): return sorted((p["part_no"], p["car_model"]) for p in c.get("/api/parts").json)


def filled(c, car, spec="10", **kw):
    pid = part(c, car_model=car, **kw).json["id"]
    r = put_spec(c, pid, [{"no": 1, "name": "길이", "spec": spec, "minor": "길이", "supplier": True}], [LOOK])
    assert r.status_code == 200, r.json
    return pid


def merge(c, *groups):
    return c.post("/api/parts/merge", json={"groups": [[{"id": i, "version": get(c, i)["version"]} for i in ids] for ids in groups]})


def split(c, pid, *cars): return c.post(f"/api/parts/{pid}/split", json={"cars": cars, "version": get(c, pid)["version"]})


def test_one_standard_for_many_cars(c):
    pid = part(c, car_model=" QL,CK , ql，RX").json["id"]
    assert get(c, pid)["car_model"] == "QL, CK, RX"
    for q in ("ck", "rx 스프링"):
        assert [p["id"] for p in c.get("/api/parts", query_string={"q": q}).json] == [pid]
    assert part(c, car_model="CK, NEW").status_code == 400                # 한 차종이 두 기준서에 들어가면 안 된다
    other = part(c, car_model="NEW").json["id"]
    assert edit_part(c, other, car_model="NEW, RX").status_code == 400
    assert edit_part(c, pid, car_model="QL,CK,RX", note="메모").status_code == 200
    assert get(c, pid)["history"][0]["change"] == "비고: (없음) → 메모"
    assert edit_part(c, pid, car_model="QL, CK").status_code == 200
    assert edit_part(c, other, car_model="NEW, RX").status_code == 200


def test_obsolete_standard_cannot_return_to_a_taken_car(c):
    a = part(c, car_model="QL").json["id"]
    assert edit_part(c, a, status="폐지").status_code == 200
    part(c, car_model="QL, CK")
    assert edit_part(c, a, status="사용").status_code == 400
    assert edit_part(c, a, note="메모").status_code == 200


def test_drawing_does_not_split_or_overlap_cars(c):
    pid = part(c, part_no="P-1", car_model="QL").json["id"]
    r = drawing_for(c, [{"part_no": "P-1", "name": "스프링", "car_model": "QL, CK"}])
    assert r.status_code == 400 and "QL" in r.json["error"]
    same = {"part_no": "P-2", "name": "스프링", "car_model": "QL"}
    assert drawing_for(c, [same, same]).status_code == 400
    edit_part(c, pid, status="폐지")
    assert drawing_for(c, [{"part_no": "P-1", "name": "스프링", "car_model": "QL"}]).status_code == 400
    assert c.get("/api/drawings").json == []


def test_merge_only_identical(app, c):
    a, b, x = filled(c, "QL"), filled(c, "CK"), filled(c, "RX", spec="11")
    sign_image(c); assert sign(c, a).status_code == 200
    d = c.get("/api/parts/duplicates").json
    assert [[p["id"] for p in s["parts"]] for s in d["same"]] == [[a, b]]
    assert d["different"][0]["cars"] == ["QL, CK", "RX"] and d["different"][0]["diff"] == ["치수 규격"]
    assert merge(c, [a, x]).status_code == 400 and merge(c, [a]).status_code == 400 and merge(c, [a, a]).status_code == 400
    assert merge(account(app, c, "viewer"), [a, b]).status_code == 403
    assert cars_of(c) == [("12345-67890", "CK"), ("12345-67890", "QL"), ("12345-67890", "RX")]
    assert merge(c, [a, b]).status_code == 200
    p = get(c, a)
    assert p["car_model"] == "QL, CK" and signed(c, a)["작성"] is None and p["items"][0]["supplier"] is True
    assert cars_of(c) == [("12345-67890", "QL, CK"), ("12345-67890", "RX")]
    old = get(c, b)
    assert old["status"] == "폐지" and old["items"] and "합침" in old["history"][0]["change"]
    assert c.get("/api/parts/duplicates").json["same"] == []


@pytest.mark.parametrize("kw", [{"note": "다름"}, {"safety": "법규-R"}, {"name": "다른 이름"}])
def test_merge_sees_basic_differences(c, kw):
    filled(c, "QL"); filled(c, "CK", **kw)
    assert c.get("/api/parts/duplicates").json["same"] == []


def test_merge_rejects_stale_screen(c):
    a, b = filled(c, "QL"), filled(c, "CK")
    old = [[{"id": i, "version": get(c, i)["version"]} for i in (a, b)]]
    put_spec(c, b, [{"no": 1, "name": "길이", "spec": "12"}])
    assert c.post("/api/parts/merge", json={"groups": old}).status_code == 409
    for bad in (None, [], [[1]], [[{"id": a}]], "x"):
        assert c.post("/api/parts/merge", json={"groups": bad}).status_code in (400, 409)


def test_split_copies_everything(c):
    mid = material(c).json["id"]; did = drawing(c).json["id"]
    a = filled(c, "QL, CK, RX", drawing_id=did, material_id=mid)
    assert split(c, a).status_code == 400 and split(c, a, "없는차").status_code == 400
    assert split(c, a, "QL", "CK", "RX").status_code == 400
    r = split(c, a, "CK"); assert r.status_code == 200, r.json
    p, n = get(c, a), get(c, r.json["id"])
    assert (p["car_model"], n["car_model"]) == ("QL, RX", "CK")
    for k in ("part_no", "name", "items", "checks", "material_id", "drawing_id", "std_rev", "spec_checked"):
        strip = lambda v: [{f: x for f, x in i.items() if f != "part_id"} for i in v] if isinstance(v, list) else v
        assert strip(p[k]) == strip(n[k]), k
    assert "나눔" in p["history"][0]["change"] and "나눔" in n["history"][0]["change"]
    put_spec(c, n["id"], [{"no": 1, "name": "길이", "spec": "99"}])
    assert get(c, a)["items"][0]["spec"] == "10"


def test_split_after_merge(c):
    a, b = filled(c, "QL"), filled(c, "CK")
    for _ in range(2):                                   # 합쳐서 폐지된 기준서가 남아 있어도 몇 번이고 나눌 수 있다
        assert merge(c, [a, b]).status_code == 200
        r = split(c, a, "CK"); assert r.status_code == 200, r.json
        b = r.json["id"]
        assert cars_of(c) == [("12345-67890", "CK"), ("12345-67890", "QL")]


# ── 한꺼번에 내보내기 ──
def exported(c, *ids):
    from openpyxl import load_workbook
    r = c.post("/api/export", json={"ids": list(ids)}); assert r.status_code == 200, r.get_data(as_text=True)
    return load_workbook(io.BytesIO(r.data))


def table(wb, title): return [list(r) for r in wb[title].iter_rows(values_only=True)]


def test_export_excel(c):
    mid = material(c).json["id"]; did = drawing(c, no="=D-1").json["id"]
    a = filled(c, "QL, CK", part_no="00123", drawing_id=did, material_id=mid)
    b = part(c, car_model="RX", part_no="B-2").json["id"]
    r = put_spec(c, a, [{"no": 1, "name": "=1+1", "spec": "10\x01 ±0.5", "lower": "9.50", "upper": "10.5", "supplier": True}, {"no": 2, "name": "각도", "lower": "-3", "upper": "007"}])
    assert r.status_code == 200, r.json
    wb = exported(c, a, b, a)
    assert wb.sheetnames == ["기준서 목록", "검사 항목", "밀시트 기준", "개정 이력", "안내"]
    rows = table(wb, "기준서 목록")
    assert [r[:3] for r in rows[1:]] == [["00123", "압축 스프링", "QL, CK"], ["B-2", "압축 스프링", "RX"]]
    assert rows[1][4:6] == ["=D-1", "A"] and "작성: -" in rows[1][14]
    ws = wb["검사 항목"]; items = [dict(zip(table(wb, "검사 항목")[0], r)) for r in table(wb, "검사 항목")[1:]]
    assert [(i["대분류"], i["번호"]) for i in items] == [("DIM'S", 1), ("DIM'S", 2), ("외관", "외관-1")]
    assert (items[0]["항목"], items[0]["규격"], items[0]["하한"], items[0]["상한"], items[0]["협력사 일상점검"], items[0]["당사 일상점검"]) == ("=1+1", "10 ±0.5", 9.5, 10.5, "○", None)
    assert (items[1]["하한"], items[1]["상한"]) == (-3, "007")
    assert ws["J2"].number_format == "0.00" and not any(x.data_type == "f" for s in wb for r in s.iter_rows() for x in r)
    assert [r[4] for r in table(wb, "밀시트 기준")[1:]] == ["C", "인장강도"] and table(wb, "밀시트 기준")[1][9] == "00123"
    assert len(table(wb, "개정 이력")) == 1 + len(get(c, a)["history"]) + len(get(c, b)["history"])


def test_export_needs_editor_and_valid_ids(app, c):
    a = filled(c, "QL")
    assert account(app, c, "viewer").post("/api/export", json={"ids": [a]}).status_code == 403
    assert account(app, c, "editor", login="user2").post("/api/export", json={"ids": [a]}).status_code == 200
    for bad in (None, [], "x", ["1"], [True]):
        assert c.post("/api/export", json={"ids": bad}).status_code == 400
    assert c.post("/api/export", json={"ids": [999]}).status_code == 404


@pytest.mark.parametrize("name, want", [("a/b:c*?", "a_b_c__"), ("끝. ", "끝"), ("CON", "_CON"), ("nul.x", "_nul.x"), ("..", "_"), ("../위", "_위"), ("가" * 200, "가" * 80)])
def test_safe_names(name, want):
    from run import safe_name
    assert safe_name(name) == want
