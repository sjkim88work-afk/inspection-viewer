"""기능 확인용 예시 데이터. 실제 부품 정보가 아니다."""
import io
import secrets

from PIL import Image, ImageDraw, ImageFont

BALLOONS = [(1, .60, .10), (2, .47, .50), (3, .57, .56), (4, .67, .62), (5, .90, .26), (6, .90, .38)]
CARS = {"예시차종A, 예시차종C": ("56.0", "610", "390", "220", "335", "361", "603", "635"),
        "예시차종B": ("52.0", "646", "376", "210", "505", "537", "823", "861")}

CHECKS = [{"major": "외관", "minor": "표면", "name": "흠, 녹, 찍힘", "spec": "없을 것", "gauge": "육안", "supplier": True, "own": True},
          {"major": "외관", "minor": "색상", "name": "도장 색상", "spec": "한도견본과 같을 것", "gauge": "한도견본"},
          {"major": "재질", "minor": "밀시트", "name": "화학성분, 기계적 성질", "spec": "밀시트 기준 만족", "gauge": "밀시트"}]
# 실제 규격값이 아니다
MILL = [{"grp": "화학성분", "name": n, "unit": "%", "lower": lo, "upper": hi} for n, lo, hi in (("C", "1", "2"), ("Si", "1", "2"), ("Mn", "1", "2"), ("P", "", "1"), ("S", "", "1"))]
MILL += [{"grp": "기계적 성질", "name": "인장강도", "unit": "MPa", "lower": "100", "upper": "200"}, {"grp": "기타", "name": "성적서 원본", "note": "로트마다 제출"}]


def drawing():
    im = Image.new("RGB", (2000, 1400), "white"); d = ImageDraw.Draw(im)
    font = lambda s: ImageFont.load_default(size=s)
    d.rectangle((30, 30, 1970, 1370), outline="black", width=4)
    d.text((740, 125), "Total number of coils  nt =", fill="black", font=font(34))
    for y in range(260, 1160, 60):
        d.line((300, y, 660, y + 45), fill="black", width=22); d.line((302, y, 658, y + 45), fill="white", width=14)
    for x, top, t in ((880, 260, "L0"), (1080, 420, "L1"), (1280, 540, "L2")):
        d.line((680, top, x + 30, top), fill="black", width=2); d.line((x, top, x, 1200), fill="black", width=3)
        d.polygon([(x, top), (x - 9, top + 28), (x + 9, top + 28)], fill="black")
        d.polygon([(x, 1200), (x - 9, 1172), (x + 9, 1172)], fill="black"); d.text((x - 60, 900), t, fill="black", font=font(36))
    d.line((300, 1200, 1400, 1200), fill="black", width=3)
    d.line((1450, 260, 1450, 640, 1640, 640, 1450, 260), fill="black", width=3)
    d.text((1660, 345), "F1 =", fill="black", font=font(36)); d.text((1660, 512), "F2 =", fill="black", font=font(36))
    d.text((60, 1310), "SAMPLE DRAWING - NOT FOR INSPECTION", fill="gray", font=font(30))
    b = io.BytesIO(); im.save(b, "PDF", resolution=170); b.seek(0)
    return b


def seed(app, store):
    """임시 관리자로 예시를 넣고 그 계정은 지운다. 관리자 계정은 사용자가 직접 만든다."""
    c = app.test_client()
    def ok(r):
        assert r.status_code == 200, r.json
        return r.json
    ok(c.post("/api/setup", json={"login": "seed", "name": "예시", "password": secrets.token_hex(16)}))
    d = ok(c.post("/api/drawings", data={"drawing_no": "SAMPLE-001", "title": "압축 스프링", "rev": "AA", "file": (drawing(), "sample.pdf")}))
    ok(c.put(f"/api/revs/{d['rev_id']}/balloons", json={"balloons": [{"no": n, "page": 1, "x": x, "y": y} for n, x, y in BALLOONS], "version": 0}))
    mid = ok(c.post("/api/materials", json={"name": "예시재질", "spec_no": "예시 규격", "rows": MILL}))["id"]
    for i, (car, v) in enumerate(CARS.items(), 1):
        pid = ok(c.post("/api/parts", json={"part_no": f"SAMPLE-1000{i}", "name": "압축 스프링", "car_model": car, "drawing_id": d["id"], "material_id": mid}))["id"]
        minor = lambda n: "권수" if n == 1 else "길이" if n < 5 else "하중"
        items = [{"no": 1, "name": "총 권수(nt)", "spec": v[0], "gauge": "육안"}]
        items += [{"no": n, "name": f"길이 {t}", "spec": f"{x} ±2", "lower": str(int(x) - 2), "upper": str(int(x) + 2), "gauge": "하이트게이지"} for n, t, x in ((2, "L0", v[1]), (3, "L1", v[2]), (4, "L2", v[3]))]
        items += [{"no": n, "name": f"하중 {t}", "kind": "C", "spec": f"{lo}~{hi}", "lower": lo, "upper": hi, "gauge": "하중시험기"} for n, t, lo, hi in ((5, "F1", v[4], v[5]), (6, "F2", v[6], v[7]))]
        ok(c.put(f"/api/parts/{pid}/items", json={"items": [{**x, "minor": minor(x["no"]), "supplier": x["no"] in (2, 5), "own": x["no"] == 5} for x in items], "checks": CHECKS, "version": 0, "reason": "제정", "std_rev": "00"}))
    store.reset_admin()
