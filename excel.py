"""기준서 여러 개를 엑셀 파일 하나로 만든다. 보기용 사본이며 다시 읽어 들이지 않는다."""
import io
import re
from datetime import datetime

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

LINE = Border(*[Side(style="thin", color="BFC7CF")] * 4)
FONT, HEAD = Font(name="맑은 고딕", size=10), Font(name="맑은 고딕", size=10, bold=True)
WHO = [("품번", 18), ("품명", 20), ("적용 차종", 20)]
LIST = WHO + [("상태", 9), ("도면번호", 16), ("도면 리비전", 12), ("넘버링 도면", 12), ("기준서 개정", 12), ("규격 확인", 16), ("안전특성", 11),
              ("밀시트 기준", 18), ("항목 수", 9), ("작성", 11), ("승인", 11), ("결재", 34), ("비고", 24)]
ITEMS = WHO + [("대분류", 10), ("번호", 9), ("소분류", 10), ("항목", 24), ("구분", 7), ("규격", 22), ("하한", 10), ("상한", 10), ("측정방법", 14),
               ("측정기", 16), ("샘플수", 9), ("판정기준", 24), ("협력사 일상점검", 11), ("당사 일상점검", 11)]
MILL = [("재질", 18), ("규격번호", 18), ("개정", 8), ("분류", 14), ("항목", 18), ("단위", 9), ("하한", 10), ("상한", 10), ("기준", 26), ("적용 품번", 40)]
HISTORY = WHO + [("개정", 8), ("일시", 17), ("변경 내용", 60), ("사유", 24), ("작성", 11), ("승인", 11)]


class Num(str):
    """숫자로 적혀 있으면 숫자로 넣을 값(하한·상한). 아니면 글자 그대로 둔다."""


def put(cell, v):
    if isinstance(v, Num) and re.fullmatch(r"-?(0|[1-9]\d{0,14})(\.\d{1,10})?", v):
        cell.value = float(v) if "." in v else int(v)
        cell.number_format = "0" + ("." + "0" * len(v.split(".")[1]) if "." in v else "")  # 10.0을 10으로 줄이지 않는다
    elif isinstance(v, int):
        cell.value = v
    elif v:
        cell.value = ILLEGAL_CHARACTERS_RE.sub("", str(v))
        cell.data_type = "s"  # '='로 시작하는 글자가 수식으로 바뀌지 않게 한다


def sheet(wb, title, cols, rows):
    ws = wb.create_sheet(title)
    for r, row in enumerate([[c[0] for c in cols], *rows], 1):
        for c, v in enumerate(row, 1):
            cell = ws.cell(r, c)
            put(cell, v)
            cell.border, cell.alignment = LINE, Alignment(vertical="center" if r == 1 else "top", wrap_text=True)
            cell.font = HEAD if r == 1 else FONT
            if r == 1:
                cell.fill = PatternFill("solid", fgColor="DDE5EC")
    for i, (_, w) in enumerate(cols, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes, ws.auto_filter.ref, ws.print_title_rows = "A2", ws.dimensions, "1:1"
    ws.page_setup.orientation, ws.page_setup.paperSize, ws.page_setup.fitToHeight = "landscape", 9, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.oddFooter.center.text = "&P / &N"


def book(parts):
    """parts: 화면에 보내는 것과 같은 기준서 자료"""
    who = lambda p: [p["part_no"], p["name"], p["car_model"]]
    wb = Workbook()
    wb.remove(wb.active)
    rows = []
    for p in parts:
        d = p["drawing"]
        rev = d["revs"][0] if d else None
        n = rev and rev["numberings"]
        rows.append(who(p) + [p["status"], d and d["drawing_no"], rev and rev["rev"], n and f"{rev['rev']}-{n[0]['num']:02d}", p["std_rev"],
                              "" if p["spec_checked"] else "도면 기준 확인 필요", p["safety"], p["material"] and p["material"]["name"],
                              len(p["items"]) + len(p["checks"]), p["author"], p["approver"],
                              "\n".join(f"{a['slot']}: " + (f"{a['name']} {a['at'][:10]}" if a.get("name") else "-") for a in p["approvals"]), p["note"]])
    sheet(wb, "기준서 목록", LIST, rows)
    yes = lambda v: "○" if v else ""
    sheet(wb, "검사 항목", ITEMS, [
        who(p) + [i.get("major", "DIM'S"), i.get("no") or i["label"], i["minor"], i["name"], i["kind"], i["spec"], Num(i["lower"]), Num(i["upper"]),
                  i["method"], i["gauge"], i["sample"], i["criteria"], yes(i["supplier"]), yes(i["own"])] for p in parts for i in p["items"] + p["checks"]])
    mats, used = {}, {}
    for p in parts:
        if p["material"]:
            mats[p["material_id"]] = p["material"]
            used.setdefault(p["material_id"], []).append(p["part_no"])
    sheet(wb, "밀시트 기준", MILL, [[m["name"], m["spec_no"], m["rev"], r["grp"], r["name"], r["unit"], Num(r["lower"]), Num(r["upper"]), r["note"],
                                 ", ".join(dict.fromkeys(used[k]))] for k, m in mats.items() for r in m["rows"]])
    sheet(wb, "개정 이력", HISTORY, [who(p) + [h["std_rev"], h["at"], h["change"], h["reason"], h["author"], h["approver"]] for p in parts for h in p["history"]])
    ws = wb.create_sheet("안내")
    ws.column_dimensions["A"].width = 90
    for r, t in enumerate((f"{datetime.now():%Y-%m-%d %H:%M}에 내보낸 사본입니다. 기준서 {len(parts)}개", "이 파일을 고쳐도 프로그램의 기준서는 바뀌지 않습니다.",
                           "이후 개정될 수 있으니 검사할 때는 프로그램에서 최신 기준서를 확인하세요."), 1):
        ws.cell(r, 1, t).font = FONT
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
