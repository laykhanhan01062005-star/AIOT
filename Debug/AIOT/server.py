#!/usr/bin/env python3
"""Máy chủ trung gian: mở web demo và ghi dữ liệu vào SQLite.

Cách chạy (đặt 3 file server.py, schema.sql, guest_tracking_demo.html cùng thư mục):
    python server.py
Rồi mở http://127.0.0.1:8000 trong trình duyệt. Nhấn Ctrl+C để tắt.
Chỉ dùng thư viện có sẵn của Python (3.9 trở lên), không cần cài thêm.
"""
import argparse
import base64
import json
import re
import sqlite3
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
HTML_FILE = HERE / "guest_tracking_demo.html"
SCHEMA_FILE = HERE / "schema.sql"
MAX_BODY = 10 * 1024 * 1024
STALE_MS = 150_000          # phiên im lặng quá lâu thì coi như đã bị tắt ngang
UID_RE = re.compile(r"^[a-z0-9]{6,40}$")


def now_ms():
    return int(time.time() * 1000)


def check_uid(value):
    if not isinstance(value, str) or not UID_RE.match(value):
        raise ValueError(f"mã không hợp lệ: {value!r}")
    return value


class Store:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        (self.data_dir / "snapshots").mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "guest_tracking.db"
        self.lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=3)
        self.db.execute("PRAGMA foreign_keys = ON")
        if not self.one("SELECT 1 FROM sqlite_master WHERE name = 'visits'"):
            script = SCHEMA_FILE.read_text(encoding="utf-8")
            self.db.executescript("BEGIN;\n" + script.replace("PRAGMA journal_mode = WAL;", "") + "\nCOMMIT;")
            self.db.execute("PRAGMA journal_mode = WAL")
        columns = [row[1] for row in self.db.execute("PRAGMA table_info(visits)")]
        if "client_uid" not in columns:
            sys.exit(f"Database {self.path} được tạo từ schema.sql bản cũ.\n"
                     "Hãy đổi tên hoặc xóa file đó rồi chạy lại.")
        self.close_stale()

    # ---------- tiện ích ----------
    def one(self, sql, args=()):
        row = self.db.execute(sql, args).fetchone()
        return row[0] if row else None

    def need(self, table, key, uid):
        found = self.one(f"SELECT {key} FROM {table} WHERE client_uid = ?", (uid,))
        if found is None:
            raise ValueError(f"không tìm thấy {table} {uid}")
        return found

    def insert(self, table, **values):
        """Thêm 1 dòng. Nếu client_uid đã có (web gửi lại) thì bỏ qua và trả về None."""
        names = ", ".join(values)
        marks = ", ".join("?" * len(values))
        cur = self.db.execute(
            f"INSERT INTO {table} ({names}) VALUES ({marks}) ON CONFLICT(client_uid) DO NOTHING",
            list(values.values()))
        return cur.lastrowid if cur.rowcount else None

    def close_stale(self):
        limit = now_ms() - STALE_MS
        rows = self.db.execute(
            "SELECT session_id, coalesce(last_heartbeat_ms, started_at_ms) FROM sessions "
            "WHERE ended_at_ms IS NULL AND coalesce(last_heartbeat_ms, started_at_ms) < ?", (limit,)).fetchall()
        for session_id, last in rows:
            self.end_session(session_id, last)

    def end_session(self, session_id, at):
        self.db.execute("UPDATE visits SET ended_at_ms = max(?, last_seen_at_ms) "
                        "WHERE session_id = ? AND ended_at_ms IS NULL", (at, session_id))
        self.db.execute("UPDATE sessions SET ended_at_ms = max(?, started_at_ms) WHERE session_id = ?",
                        (at, session_id))

    # ---------- người quen ----------
    def person_id(self, name, at):
        found = self.one("SELECT person_id FROM persons WHERE name = ? AND deleted_at_ms IS NULL", (name,))
        if found is None:
            found = self.db.execute("INSERT INTO persons (name, created_at_ms) VALUES (?, ?)", (name, at)).lastrowid
        return found

    def any_person_id(self, name, at):
        """Tìm theo tên, kể cả người đã xóa (lịch sử đến muộn). Không có thì tạo mới."""
        if name is None:
            return None
        found = self.one("SELECT person_id FROM persons WHERE name = ? "
                         "ORDER BY deleted_at_ms IS NOT NULL, person_id DESC", (name,))
        return found if found is not None else self.person_id(name, at)

    def on_sample_add(self, e):
        uid = check_uid(e["uid"])
        if self.one("SELECT 1 FROM face_samples WHERE client_uid = ?", (uid,)):
            return
        vector = [float(x) for x in e["d"]]
        self.insert("face_samples", client_uid=uid, person_id=self.person_id(str(e["name"]), e["at"]),
                    descriptor=struct.pack(f"<{len(vector)}f", *vector), dim=len(vector),
                    recog_model=e["recog_model"], source_file=e.get("source"), created_at_ms=e["at"])

    def on_sample_delete(self, e):
        person = self.one("SELECT person_id FROM face_samples WHERE client_uid = ?", (e["uid"],))
        if person is None:
            return
        self.db.execute("UPDATE face_samples SET deleted_at_ms = ? WHERE client_uid = ? AND deleted_at_ms IS NULL",
                        (e["at"], e["uid"]))
        if not self.one("SELECT 1 FROM face_samples WHERE person_id = ? AND deleted_at_ms IS NULL", (person,)):
            self.db.execute("UPDATE persons SET deleted_at_ms = ? WHERE person_id = ? AND deleted_at_ms IS NULL",
                            (e["at"], person))

    def active_samples(self):
        rows = self.db.execute(
            "SELECT f.client_uid, p.name, f.descriptor, f.dim, f.source_file FROM face_samples f "
            "JOIN persons p USING (person_id) WHERE f.deleted_at_ms IS NULL AND p.deleted_at_ms IS NULL "
            "AND f.client_uid IS NOT NULL ORDER BY f.sample_id")
        return [{"uid": u, "name": n, "d": list(struct.unpack(f"<{dim}f", blob)), "source": src}
                for u, n, blob, dim, src in rows]

    # ---------- phiên, thiết lập ----------
    def on_session_start(self, e):
        self.close_stale()
        ip = str(e["ip"])
        camera = self.one("SELECT camera_id FROM cameras WHERE ip_address = ?", (ip,))
        if camera is None:
            camera = self.db.execute("INSERT INTO cameras (name, ip_address) VALUES (?, ?)",
                                     (f"Camera {ip}", ip)).lastrowid
        self.insert("sessions", client_uid=check_uid(e["uid"]), camera_id=camera, started_at_ms=e["at"],
                    last_heartbeat_ms=e["at"], speed_factor=e["speed"], grace_ms=e["grace_ms"],
                    tg_interval_ms=e["tg_interval_ms"], level2_after_s=e["level2_s"],
                    level3_after_s=e["level3_s"], detector_model=e["detector_model"],
                    recog_model=e["recog_model"])

    def on_heartbeat(self, e):
        session = self.one("SELECT session_id FROM sessions WHERE client_uid = ?", (e["session"],))
        if session is None:
            return
        # Nếu phiên bị đóng nhầm (tab bị trình duyệt cho "ngủ") thì mở lại
        self.db.execute("UPDATE sessions SET last_heartbeat_ms = ?, "
                        "ended_at_ms = CASE WHEN ended_at_ms < ? THEN NULL ELSE ended_at_ms END "
                        "WHERE session_id = ?", (e["at"], e["at"], session))

    def on_session_end(self, e):
        self.end_session(self.need("sessions", "session_id", e["session"]), e["at"])

    def on_config(self, e):
        self.insert("configs", client_uid=check_uid(e["uid"]),
                    session_id=self.need("sessions", "session_id", e["session"]), applied_at_ms=e["at"],
                    zone_w_pct=e["zw"], zone_h_pct=e["zh"], match_threshold=e["th"],
                    det_input_size=e["det_input"], det_score_threshold=e["det_score"],
                    frame_w=e["frame_w"], frame_h=e["frame_h"])

    # ---------- lượt xuất hiện ----------
    def on_visit(self, e):
        """Tạo mới hoặc cập nhật một lượt xuất hiện."""
        uid = check_uid(e["uid"])
        ended = max(e["ended"], e["last_seen"]) if e.get("ended") else None
        descriptor = None
        if e.get("d"):
            descriptor = struct.pack(f"<{len(e['d'])}f", *e["d"])
        if self.one("SELECT 1 FROM visits WHERE client_uid = ?", (uid,)) is None:
            known = e["kind"] == "known"
            self.insert("visits", client_uid=uid, session_id=self.need("sessions", "session_id", e["session"]),
                        kind=e["kind"], person_id=self.any_person_id(e["person"], e["start"]) if known else None,
                        track_no=None if known else e["track_no"], started_at_ms=e["start"],
                        last_seen_at_ms=e["last_seen"])
        self.db.execute(
            "UPDATE visits SET last_seen_at_ms = max(last_seen_at_ms, ?), ended_at_ms = ?, "
            "sighting_count = ?, best_distance = ?, descriptor = coalesce(?, descriptor) WHERE client_uid = ?",
            (e["last_seen"], ended, e["count"], e["best"], descriptor, uid))

    def on_sighting(self, e):
        self.insert("sightings", client_uid=check_uid(e["uid"]),
                    visit_id=self.need("visits", "visit_id", e["visit"]),
                    config_id=self.need("configs", "config_id", e["config"]), seen_at_ms=e["at"],
                    box_x=e["x"], box_y=e["y"], box_w=e["w"], box_h=e["h"], det_score=e["score"],
                    match_distance=e["dist"], nearest_person_id=self.any_person_id(e["nearest"], e["at"]),
                    is_match=1 if e["is_match"] else 0, alert_level=e["level"],
                    fetch_ms=e["fetch_ms"], loop_ms=e["loop_ms"])

    def on_snapshot(self, e):
        uid = check_uid(e["uid"])
        visit = self.need("visits", "visit_id", e["visit"])
        header, _, payload = e["image"].partition(",")
        data = base64.b64decode(payload, validate=True)
        if not header.startswith("data:image/jpeg") or data[:2] != b"\xff\xd8":
            raise ValueError("ảnh không phải JPEG")
        relative = f"snapshots/{uid}.jpg"
        (self.data_dir / relative).write_bytes(data)
        self.db.execute("INSERT INTO snapshots (visit_id, captured_at_ms, file_path, width, height, size_bytes) "
                        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(file_path) DO NOTHING",
                        (visit, e["at"], relative, e["width"], e["height"], len(data)))

    # ---------- Telegram, sự cố ----------
    def on_notification(self, e):
        session = self.need("sessions", "session_id", e["session"]) if e.get("session") else None
        error = e.get("error")
        if error:  # phòng khi thông báo lỗi có chứa Bot Token
            error = re.sub(r"\d{5,}:[A-Za-z0-9_-]{20,}", "<token>", str(error))
        new_id = self.insert(
            "notifications", client_uid=check_uid(e["uid"]), session_id=session, kind=e["kind"],
            built_at_ms=e["built"], acked_at_ms=e["acked"], wait_ms=e["wait_ms"], net_ms=e["net_ms"],
            stranger_count=len(e["visits"]), message_text=e["text"], success=1 if e["ok"] else 0,
            error_text=error)
        if new_id is None:
            return
        for item in e["visits"]:
            visit = self.one("SELECT visit_id FROM visits WHERE client_uid = ?", (item["visit"],))
            if visit is not None:
                self.db.execute("INSERT INTO notification_visits VALUES (?, ?, ?, ?, ?)",
                                (new_id, visit, item["msg_s"], item["ack_s"], item["level"]))

    def on_event_start(self, e):
        self.insert("system_events", client_uid=check_uid(e["uid"]),
                    session_id=self.need("sessions", "session_id", e["session"]),
                    event_type=e["event_type"], started_at_ms=e["at"], detail=e.get("detail"))

    def on_event_end(self, e):
        self.db.execute("UPDATE system_events SET recovered_at_ms = max(?, started_at_ms) WHERE client_uid = ?",
                        (e["at"], e["uid"]))

    # ---------- nhận một gói sự kiện ----------
    def apply(self, events):
        saved, rejected = 0, 0
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                priority = {"session_start": 0, "session_end": 4}
                ordered = sorted(events, key=lambda event: priority.get(str(event.get("type")), 2))
                for event in ordered:
                    self.db.execute("SAVEPOINT one_event")
                    try:
                        kind = str(event.get("type"))
                        handler = getattr(self, "on_" + kind, None)
                        if handler is None:
                            raise ValueError(f"loại sự kiện lạ: {kind}")
                        handler(event)
                        saved += 1
                    except sqlite3.OperationalError:
                        raise  # database đang bị khóa, đĩa đầy...: để web gửi lại sau
                    except Exception as error:  # một dòng hỏng không được làm kẹt cả hàng đợi
                        self.db.execute("ROLLBACK TO one_event")
                        rejected += 1
                        print(f"Bỏ qua 1 sự kiện {event.get('type') if isinstance(event, dict) else '?'}: {error}")
                    self.db.execute("RELEASE one_event")
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return {"saved": saved, "rejected": rejected}


def make_handler(store):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, body, content_type="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def local_request(self):
            """Chỉ nhận yêu cầu từ chính máy này, từ đúng trang web này."""
            port = self.server.server_address[1]
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in hosts and (
                origin is None or origin in {"http://" + h for h in hosts})

        def do_GET(self):
            if not self.local_request():
                return self.reply(403, {"error": "forbidden"})
            path = urlsplit(self.path).path
            if path in ("/", "/" + HTML_FILE.name):
                return self.reply(200, HTML_FILE.read_bytes(), "text/html; charset=utf-8")
            self.reply(404, {"error": "not found"})

        def do_POST(self):
            if not self.local_request() or not self.headers.get("Content-Type", "").startswith("application/json"):
                return self.reply(403, {"error": "forbidden"})
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= MAX_BODY:
                    return self.reply(413, {"error": "gói dữ liệu quá lớn hoặc rỗng"})
                body = json.loads(self.rfile.read(length))
                path = urlsplit(self.path).path
                if path == "/api/events":
                    return self.reply(200, store.apply(body["events"]))
                if path == "/api/sync":  # web gửi người quen đang có, nhận lại danh sách chuẩn
                    store.apply([dict(s, type="sample_add") for s in body["samples"]])
                    with store.lock:
                        return self.reply(200, {"samples": store.active_samples()})
                self.reply(404, {"error": "not found"})
            except sqlite3.OperationalError as error:
                print("Chưa ghi được database:", error)
                self.reply(503, {"error": str(error)})
            except (ValueError, KeyError, TypeError) as error:
                self.reply(400, {"error": str(error)})

        def log_message(self, *args):
            pass  # không in mỗi yêu cầu cho đỡ rối

    return Handler


def main():
    parser = argparse.ArgumentParser(description="Máy chủ ghi dữ liệu Guest Tracking")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data", default=str(HERE / "data"), help="thư mục chứa database và ảnh")
    args = parser.parse_args()
    for needed in (HTML_FILE, SCHEMA_FILE):
        if not needed.exists():
            sys.exit(f"Thiếu file {needed.name} trong thư mục {HERE}")
    store = Store(args.data)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(store))
    print(f"Database: {store.path}")
    print(f"Mở trình duyệt tại: http://127.0.0.1:{args.port}   (Ctrl+C để tắt)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nĐã tắt.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
