"""네트워크 폴더 저장소.

네트워크 폴더의 DB 파일은 직접 열지 않는다. 저장할 때마다
  versions/<임의이름>.db   완성된 DB (이후 절대 수정하지 않음)
  versions/v00000012.json  위 파일을 가리키는 번호표
를 만든다. 번호표는 '없을 때만 만들기'로 생성하므로 같은 번호는 한 PC만 차지한다.
번호를 뺏긴 쪽은 Conflict를 받고 최신 버전에서 다시 시작한다.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time
import uuid
from datetime import date
from pathlib import Path

MARK = "검사기준서.json"
FOLDER = "검사기준서_데이터"
KEEP = 50          # 네트워크 폴더에 남길 최근 버전 수
KEEP_DAYS = 30     # 하루 한 개씩 남길 백업 수
SYNC = ("onedrive", "cloudstorage", "dropbox", "google drive", "icloud", "mobile documents")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE, name TEXT NOT NULL, role TEXT NOT NULL,
  password TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, must_change INTEGER NOT NULL DEFAULT 0,
  version INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS drawings(
  id INTEGER PRIMARY KEY, drawing_no TEXT NOT NULL UNIQUE, title TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS revs(
  id INTEGER PRIMARY KEY, drawing_id INTEGER NOT NULL REFERENCES drawings(id), rev TEXT NOT NULL,
  rev_date TEXT DEFAULT '', note TEXT DEFAULT '', filename TEXT NOT NULL, pages INTEGER NOT NULL,
  is_current INTEGER NOT NULL DEFAULT 0, balloons_ok INTEGER NOT NULL DEFAULT 1,
  folder TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0, UNIQUE(drawing_id, rev));
CREATE TABLE IF NOT EXISTS balloons(
  rev_id INTEGER NOT NULL REFERENCES revs(id), no INTEGER NOT NULL, page INTEGER NOT NULL,
  x REAL NOT NULL, y REAL NOT NULL, PRIMARY KEY(rev_id, no));
CREATE TABLE IF NOT EXISTS numberings(
  rev_id INTEGER NOT NULL REFERENCES revs(id), num INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL,
  change TEXT NOT NULL, reason TEXT DEFAULT '', balloons TEXT NOT NULL, PRIMARY KEY(rev_id, num));
CREATE TABLE IF NOT EXISTS parts(
  id INTEGER PRIMARY KEY, part_no TEXT NOT NULL, name TEXT NOT NULL, car_model TEXT NOT NULL DEFAULT '',
  drawing_id INTEGER REFERENCES drawings(id),
  safety TEXT DEFAULT '해당없음', status TEXT DEFAULT '사용', note TEXT DEFAULT '', std_rev TEXT DEFAULT '',
  author TEXT DEFAULT '', approver TEXT DEFAULT '', checked_rev_id INTEGER, version INTEGER NOT NULL DEFAULT 0,
  UNIQUE(part_no, car_model));
CREATE TABLE IF NOT EXISTS items(
  part_id INTEGER NOT NULL REFERENCES parts(id), no INTEGER NOT NULL, name TEXT NOT NULL, kind TEXT DEFAULT '',
  spec TEXT DEFAULT '', lower TEXT DEFAULT '', upper TEXT DEFAULT '', method TEXT DEFAULT '',
  gauge TEXT DEFAULT '', sample TEXT DEFAULT '', criteria TEXT DEFAULT '', PRIMARY KEY(part_id, no));
CREATE TABLE IF NOT EXISTS history(
  id INTEGER PRIMARY KEY, part_id INTEGER NOT NULL REFERENCES parts(id), std_rev TEXT, at TEXT NOT NULL,
  change TEXT NOT NULL, reason TEXT DEFAULT '', author TEXT DEFAULT '', approver TEXT DEFAULT '');
"""
# v1.0.0 뒤에 더한 표. 예전 데이터에는 없으므로 저장할 때마다 없으면 만든다.
# 예전 프로그램이 저장해도 지워지지 않도록 기존 표에 칸을 더하지 않고 표를 따로 둔다
ADDED = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS signatures(login TEXT PRIMARY KEY, folder TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS signs(
  part_id INTEGER NOT NULL REFERENCES parts(id), slot TEXT NOT NULL, login TEXT NOT NULL, name TEXT NOT NULL,
  folder TEXT NOT NULL, at TEXT NOT NULL, stamp TEXT NOT NULL, PRIMARY KEY(part_id, slot));
CREATE TABLE IF NOT EXISTS item_minors(part_id INTEGER NOT NULL, no INTEGER NOT NULL, minor TEXT NOT NULL, PRIMARY KEY(part_id, no));
CREATE TABLE IF NOT EXISTS daily(
  part_id INTEGER NOT NULL, item TEXT NOT NULL, supplier INTEGER NOT NULL, own INTEGER NOT NULL, PRIMARY KEY(part_id, item));
CREATE TABLE IF NOT EXISTS checks(
  part_id INTEGER NOT NULL REFERENCES parts(id), major TEXT NOT NULL, seq INTEGER NOT NULL, minor TEXT NOT NULL,
  name TEXT NOT NULL, kind TEXT, spec TEXT, lower TEXT, upper TEXT, method TEXT, gauge TEXT, sample TEXT, criteria TEXT,
  PRIMARY KEY(part_id, major, seq));
CREATE TABLE IF NOT EXISTS materials(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, spec_no TEXT NOT NULL, rev TEXT NOT NULL, note TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS material_rows(
  material_id INTEGER NOT NULL REFERENCES materials(id), seq INTEGER NOT NULL, grp TEXT NOT NULL, name TEXT NOT NULL,
  unit TEXT NOT NULL, lower TEXT NOT NULL, upper TEXT NOT NULL, note TEXT NOT NULL, PRIMARY KEY(material_id, seq));
CREATE TABLE IF NOT EXISTS material_history(
  id INTEGER PRIMARY KEY, material_id INTEGER NOT NULL REFERENCES materials(id), rev TEXT NOT NULL, at TEXT NOT NULL,
  change TEXT NOT NULL, reason TEXT NOT NULL, author TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS part_material(
  part_id INTEGER PRIMARY KEY REFERENCES parts(id), material_id INTEGER NOT NULL REFERENCES materials(id));
"""



class NotConnected(Exception):
    """네트워크 폴더를 읽을 수 없음"""


class Conflict(Exception):
    """다른 PC가 먼저 저장함"""


def connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def is_sync_folder(path: Path) -> bool:
    return any(s in part.lower() for part in path.parts for s in SYNC)


def find(path: Path) -> Path | None:
    """고른 폴더 자체 또는 그 안의 데이터 폴더를 찾는다."""
    return next((p for p in (path, path / FOLDER) if (p / MARK).is_file()), None)


def copy_new(src: Path, dest: Path) -> None:
    """다 복사된 뒤에만 dest가 보이게 한다."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.name}.{uuid.uuid4().hex}.tmp")
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


class Store:
    def __init__(self, root: Path, cache: Path):
        self.root, self.versions = Path(root), Path(root) / "versions"
        try:
            self.id = json.loads((self.root / MARK).read_text(encoding="utf-8"))["id"]
        except (OSError, ValueError, KeyError) as e:
            raise NotConnected from e
        self.cache = Path(cache) / "cache" / self.id
        self.cache.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    @classmethod
    def create(cls, folder: Path, cache: Path) -> "Store":
        root = Path(folder) / FOLDER
        root.mkdir()
        try:
            for d in ("versions", "drawings", "backup"):
                (root / d).mkdir()
            probe = root / "versions" / "probe"
            probe.touch(exist_ok=False)
            try:
                probe.touch(exist_ok=False)
                raise OSError("이 네트워크 폴더는 동시 저장을 안전하게 처리하지 못합니다.")
            except FileExistsError:
                probe.unlink()
            (root / MARK).write_text(json.dumps({"id": uuid.uuid4().hex}), encoding="utf-8")
            store = cls(root, cache)
            tmp = store.temp()
            con = connect(tmp); con.executescript(SCHEMA + ADDED); con.close()
            store.publish(0, tmp)
            return store
        except BaseException:
            shutil.rmtree(root, ignore_errors=True)  # 방금 직접 만든 폴더만 지운다
            raise

    def temp(self) -> Path:
        return self.cache / f"{uuid.uuid4().hex}.work"

    def _numbers(self):
        with os.scandir(self.versions) as it:
            return sorted((int(e.name[1:-5]) for e in it if e.name.startswith("v") and e.name.endswith(".json")
                           and e.name[1:-5].isdigit()), reverse=True)

    def _manifest(self, n):
        m = json.loads((self.versions / f"v{n:08d}.json").read_text(encoding="utf-8"))
        return m["file"], m["sha256"]

    def current(self) -> tuple[int, int, Path]:
        """(가장 큰 번호, 사용할 번호, 이 PC에 복사된 DB)"""
        try:
            for attempt in range(8):
                nums = self._numbers()
                for n in nums:
                    try:
                        name, sha = self._manifest(n)
                        return nums[0], n, self._fetch(name, sha)
                    except (ValueError, KeyError, FileNotFoundError):
                        if attempt < 5:   # 지금 쓰는 중일 수 있으니 잠시 기다린다
                            break
                time.sleep(.1)
        except OSError as e:
            raise NotConnected from e
        raise NotConnected

    def number(self) -> int:
        return self.current()[1]

    def _fetch(self, name, sha):
        local = self.cache / name
        with self.lock:
            if not local.exists():
                copy_new(self.versions / name, local)
                if hashlib.sha256(local.read_bytes()).hexdigest() != sha:
                    local.unlink()
                    raise ValueError("incomplete")
                for old in sorted(self.cache.glob("*.db"), key=lambda p: p.stat().st_mtime)[:-5]:
                    try:
                        old.unlink()
                    except OSError:
                        pass  # Windows에서 아직 읽는 중
        return local

    def open(self) -> sqlite3.Connection:
        for _ in range(3):
            path = self.current()[2]
            try:
                con = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
                con.row_factory = sqlite3.Row
                con.execute("SELECT 1 FROM users LIMIT 1")
                return con
            except sqlite3.OperationalError:
                continue  # 여는 사이 오래된 사본이 정리됨
        raise NotConnected

    def checkout(self) -> tuple[int, Path]:
        tmp = self.temp()
        top, _, path = self.current()
        shutil.copyfile(path, tmp)
        return top, tmp

    def publish(self, base: int, tmp: Path) -> None:
        name = f"{uuid.uuid4().hex}.db"
        blob, ticket = self.versions / name, self.versions / f"v{base + 1:08d}.json"
        raw = tmp.read_bytes()
        body = json.dumps({"file": name, "sha256": hashlib.sha256(raw).hexdigest()}).encode()
        try:
            self._write(blob, raw)
            self._write(ticket, body)
        except FileExistsError:
            blob.unlink(missing_ok=True)
            raise Conflict
        except OSError:
            # 번호표가 만들어졌을 수도 있으므로, 없을 때만 본문을 정리한다
            try:
                if not ticket.exists():
                    blob.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        finally:
            tmp.unlink(missing_ok=True)
        try:
            self._tidy(raw)
        except OSError:
            pass  # 정리는 다음 저장 때 다시 시도

    @staticmethod
    def _write(path, raw):
        with open(path, "xb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())

    def _tidy(self, raw):
        day = self.root / "backup" / f"data_{date.today():%Y%m%d}.db"
        if not day.exists():
            self._write(day, raw)
            for old in sorted((self.root / "backup").glob("data_*.db"))[:-KEEP_DAYS]:
                old.unlink(missing_ok=True)
        for n in self._numbers()[KEEP:]:
            try:
                name = self._manifest(n)[0]
            except (ValueError, KeyError):
                name = None
            except FileNotFoundError:
                continue  # 다른 PC가 이미 정리함
            (self.versions / f"v{n:08d}.json").unlink(missing_ok=True)
            if name:
                (self.versions / Path(name).name).unlink(missing_ok=True)

    def reset_admin(self) -> None:
        """관리자 계정만 지워 처음 설정 화면이 다시 나오게 한다. 다른 데이터와 계정은 그대로 둔다."""
        for _ in range(20):
            base, tmp = self.checkout()
            con = connect(tmp); con.executescript(ADDED)
            con.execute("DELETE FROM signatures WHERE login IN (SELECT login FROM users WHERE role='admin')")
            con.execute("DELETE FROM users WHERE role='admin'"); con.commit(); con.close()
            try:
                return self.publish(base, tmp)
            except Conflict:
                continue
        raise Conflict
