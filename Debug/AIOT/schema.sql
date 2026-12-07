-- ============================================================
-- Guest Tracking Camera - Cơ sở dữ liệu lịch sử nhận diện
-- Hệ quản trị: SQLite 3.31 trở lên
-- Mọi cột *_ms là thời điểm tính bằng mili giây kiểu Unix (giờ UTC),
-- lấy bằng Date.now() trong JavaScript. Khi xem thì cộng 7 giờ.
-- ============================================================
PRAGMA foreign_keys = ON;      -- phải bật lại mỗi lần mở kết nối
PRAGMA journal_mode = WAL;     -- vừa ghi vừa đọc được

-- 1. Camera
CREATE TABLE cameras (
  camera_id   INTEGER PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,                 -- 'Phòng khách'
  ip_address  TEXT,                                 -- ô "IP của ESP32"
  location    TEXT,
  board       TEXT DEFAULT 'ESP32-S3-CAM N16R8 + OV2640'
);

-- 2. Phiên giám sát: từ lúc bấm "Bắt đầu" đến lúc bấm "Dừng"
CREATE TABLE sessions (
  session_id      INTEGER PRIMARY KEY,
  client_uid      TEXT UNIQUE,                      -- mã do web tạo, chống ghi trùng khi gửi lại
  last_heartbeat_ms INTEGER,                        -- web báo "còn chạy" mỗi 10 giây
  camera_id       INTEGER NOT NULL REFERENCES cameras(camera_id),
  started_at_ms   INTEGER NOT NULL,
  ended_at_ms     INTEGER,                          -- NULL = đang chạy hoặc bị tắt ngang
  speed_factor    REAL    NOT NULL DEFAULT 1 CHECK (speed_factor >= 1),  -- ?speed=30
  grace_ms        INTEGER NOT NULL DEFAULT 5000,    -- GRACE_MS
  tg_interval_ms  INTEGER NOT NULL DEFAULT 10000,   -- TG_INTERVAL_MS
  level2_after_s  INTEGER NOT NULL DEFAULT 120,
  level3_after_s  INTEGER NOT NULL DEFAULT 300,
  detector_model  TEXT    NOT NULL DEFAULT 'TinyFaceDetector',
  recog_model     TEXT    NOT NULL DEFAULT 'face-api faceRecognitionNet 1.7.13',
  match_metric    TEXT    NOT NULL DEFAULT 'euclidean'
                  CHECK (match_metric IN ('euclidean','cosine')),
  CHECK (ended_at_ms IS NULL OR ended_at_ms >= started_at_ms),
  CHECK (level3_after_s > level2_after_s)
);

-- 3. Thiết lập (thêm 1 dòng mỗi khi kéo thanh trượt hoặc đổi cỡ ảnh)
CREATE TABLE configs (
  config_id           INTEGER PRIMARY KEY,
  client_uid          TEXT UNIQUE,
  session_id          INTEGER NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
  applied_at_ms       INTEGER NOT NULL,
  zone_w_pct          INTEGER NOT NULL CHECK (zone_w_pct BETWEEN 20 AND 100),
  zone_h_pct          INTEGER NOT NULL CHECK (zone_h_pct BETWEEN 20 AND 100),
  match_threshold     REAL    NOT NULL CHECK (match_threshold > 0),
  det_input_size      INTEGER NOT NULL DEFAULT 320,
  det_score_threshold REAL    NOT NULL DEFAULT 0.5,
  frame_w             INTEGER NOT NULL DEFAULT 320,
  frame_h             INTEGER NOT NULL DEFAULT 240
);

-- 4. Người quen
CREATE TABLE persons (
  person_id      INTEGER PRIMARY KEY,
  name           TEXT    NOT NULL,
  relation       TEXT    CHECK (relation IN ('family','guest','other')),
  created_at_ms  INTEGER NOT NULL,
  deleted_at_ms  INTEGER                            -- "xóa mềm": giữ lại lịch sử cũ
);
-- Không cho 2 người đang hoạt động trùng tên
CREATE UNIQUE INDEX ux_person_name ON persons(name) WHERE deleted_at_ms IS NULL;

-- 5. Ảnh mẫu và vector khuôn mặt (1 người có nhiều dòng)
CREATE TABLE face_samples (
  sample_id      INTEGER PRIMARY KEY,
  client_uid     TEXT UNIQUE,
  person_id      INTEGER NOT NULL REFERENCES persons(person_id),
  descriptor     BLOB    NOT NULL,                  -- Float32Array ghi thẳng
  dim            INTEGER NOT NULL DEFAULT 128,
  recog_model    TEXT    NOT NULL,                  -- vector khác mô hình thì không so được
  source_file    TEXT,                              -- tên file ảnh đã tải lên
  image_path     TEXT,
  created_at_ms  INTEGER NOT NULL,
  deleted_at_ms  INTEGER,
  CHECK (length(descriptor) = dim * 4)
);
CREATE INDEX ix_sample_person ON face_samples(person_id);

-- 6. Lượt xuất hiện: BẢNG LỊCH SỬ CHÍNH
--    Một người đứng trong vùng liên tục = 1 dòng
CREATE TABLE visits (
  visit_id          INTEGER PRIMARY KEY,
  client_uid        TEXT UNIQUE,
  session_id        INTEGER NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
  kind              TEXT    NOT NULL CHECK (kind IN ('known','stranger')),
  person_id         INTEGER REFERENCES persons(person_id),   -- chỉ người quen
  track_no          INTEGER,                                 -- số #id trên màn hình, chỉ người lạ
  started_at_ms     INTEGER NOT NULL,
  last_seen_at_ms   INTEGER NOT NULL,
  ended_at_ms       INTEGER,                                 -- NULL = còn trong vùng
  sighting_count    INTEGER NOT NULL DEFAULT 1,              -- số khung hình đã thấy
  best_distance     REAL,                                    -- khoảng cách nhỏ nhất tới người quen
  descriptor        BLOB,                                    -- vector mới nhất của người lạ
  review_label      TEXT CHECK (review_label IN ('known','stranger','false_detection')),
  truth_person_id   INTEGER REFERENCES persons(person_id),   -- người thật (khi chấm lại)
  reviewed_at_ms    INTEGER,
  note              TEXT,
  CHECK ((kind='known'    AND person_id IS NOT NULL AND track_no IS NULL) OR
         (kind='stranger' AND person_id IS NULL     AND track_no IS NOT NULL)),
  CHECK (last_seen_at_ms >= started_at_ms),
  CHECK (ended_at_ms IS NULL OR ended_at_ms >= last_seen_at_ms),
  CHECK ((review_label = 'known') = (truth_person_id IS NOT NULL) OR review_label IS NULL),
  UNIQUE (session_id, track_no)     -- track_no quay lại 1 khi tải lại trang
);
CREATE INDEX ix_visit_time   ON visits(started_at_ms);
CREATE INDEX ix_visit_person ON visits(person_id, started_at_ms);
CREATE INDEX ix_visit_open   ON visits(session_id) WHERE ended_at_ms IS NULL;

-- 7. Lần nhìn thấy (lấy mẫu, KHÔNG lưu mọi khung hình)
CREATE TABLE sightings (
  sighting_id        INTEGER PRIMARY KEY,
  client_uid         TEXT UNIQUE,
  visit_id           INTEGER NOT NULL REFERENCES visits(visit_id) ON DELETE CASCADE,
  config_id          INTEGER NOT NULL REFERENCES configs(config_id),
  seen_at_ms         INTEGER NOT NULL,
  box_x              REAL NOT NULL,
  box_y              REAL NOT NULL,
  box_w              REAL NOT NULL CHECK (box_w > 0),
  box_h              REAL NOT NULL CHECK (box_h > 0),
  det_score          REAL CHECK (det_score BETWEEN 0 AND 1),
  match_distance     REAL,                          -- NULL khi chưa có người quen nào
  nearest_person_id  INTEGER REFERENCES persons(person_id),  -- giống ai nhất
  is_match           INTEGER NOT NULL CHECK (is_match IN (0,1)),
  alert_level        INTEGER CHECK (alert_level BETWEEN 1 AND 3),
  fetch_ms           INTEGER,                       -- "Tải ảnh"
  loop_ms            INTEGER                        -- "Tổng 1 vòng"
);
CREATE INDEX ix_sighting_visit ON sightings(visit_id, seen_at_ms);

-- 8. Ảnh chụp làm bằng chứng (file nằm trên đĩa/thẻ SD, DB chỉ lưu đường dẫn)
CREATE TABLE snapshots (
  snapshot_id    INTEGER PRIMARY KEY,
  visit_id       INTEGER NOT NULL REFERENCES visits(visit_id) ON DELETE CASCADE,
  captured_at_ms INTEGER NOT NULL,
  file_path      TEXT    NOT NULL UNIQUE,
  width          INTEGER,
  height         INTEGER,
  size_bytes     INTEGER
);
CREATE INDEX ix_snapshot_visit ON snapshots(visit_id);

-- 9. Tin nhắn Telegram và độ trễ (thay cho tgLog)
CREATE TABLE notifications (
  notification_id      INTEGER PRIMARY KEY,
  client_uid           TEXT UNIQUE,
  session_id           INTEGER REFERENCES sessions(session_id) ON DELETE CASCADE,  -- NULL: tin thử trước khi chạy
  kind                 TEXT    NOT NULL CHECK (kind IN ('first','repeat','test')),
  built_at_ms          INTEGER NOT NULL,            -- lúc chốt nội dung tin
  acked_at_ms          INTEGER,                     -- Telegram phản hồi (hoặc báo lỗi)
  phone_received_at_ms INTEGER,                     -- đo tay
  wait_ms              INTEGER,
  net_ms               INTEGER,
  total_ms             INTEGER GENERATED ALWAYS AS (max(coalesce(wait_ms,0),0) + net_ms) VIRTUAL,
  stranger_count       INTEGER NOT NULL DEFAULT 0,
  message_text         TEXT    NOT NULL,
  success              INTEGER CHECK (success IN (0,1)),   -- NULL = đang gửi
  error_text           TEXT,
  snapshot_id          INTEGER REFERENCES snapshots(snapshot_id) ON DELETE SET NULL
);
CREATE INDEX ix_noti_time ON notifications(built_at_ms);

-- 10. Mỗi tin nhắc đến những người lạ nào
CREATE TABLE notification_visits (
  notification_id  INTEGER NOT NULL REFERENCES notifications(notification_id) ON DELETE CASCADE,
  visit_id         INTEGER NOT NULL REFERENCES visits(visit_id) ON DELETE CASCADE,
  elapsed_msg_s    REAL    NOT NULL,                -- bộ đếm ghi trong tin
  elapsed_ack_s    REAL,                            -- bộ đếm lúc Telegram xác nhận
  level_in_msg     INTEGER NOT NULL CHECK (level_in_msg BETWEEN 1 AND 3),
  PRIMARY KEY (notification_id, visit_id)
);
CREATE INDEX ix_nv_visit ON notification_visits(visit_id);

-- 11. Sự cố hệ thống (đo mục tiêu hoạt động > 98%, phục hồi < 10 giây)
CREATE TABLE system_events (
  event_id        INTEGER PRIMARY KEY,
  client_uid      TEXT UNIQUE,
  session_id      INTEGER NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
  event_type      TEXT    NOT NULL CHECK (event_type IN
                  ('camera_lost','wifi_lost','model_error','telegram_error','other')),
  started_at_ms   INTEGER NOT NULL,
  recovered_at_ms INTEGER,
  detail          TEXT,
  CHECK (recovered_at_ms IS NULL OR recovered_at_ms >= started_at_ms)
);
CREATE INDEX ix_event_session ON system_events(session_id, started_at_ms);

-- ============================================================
-- VIEW: bảng "ảo" để xem báo cáo nhanh
-- ============================================================

-- Lịch sử dễ đọc
CREATE VIEW v_visit_history AS
SELECT t.visit_id,
       datetime(t.started_at_ms/1000, 'unixepoch', '+7 hours')   AS bat_dau,
       datetime(t.last_seen_at_ms/1000, 'unixepoch', '+7 hours') AS thay_lan_cuoi,
       c.name AS camera,
       CASE t.kind WHEN 'known' THEN p.name ELSE 'Người lạ #' || t.track_no END AS doi_tuong,
       t.kind,
       round(t.thoi_luong_s, 1) AS thoi_luong_s,
       CASE WHEN t.kind = 'known' THEN NULL
            WHEN t.thoi_luong_s >= t.level3_after_s THEN 3
            WHEN t.thoi_luong_s >= t.level2_after_s THEN 2
            ELSE 1 END AS muc_cao_nhat,
       round(t.best_distance, 2) AS khoang_cach_tot_nhat,
       t.speed_factor
FROM (SELECT v.*, s.camera_id, s.speed_factor, s.level2_after_s, s.level3_after_s,
             (v.last_seen_at_ms - v.started_at_ms) / 1000.0 *
             CASE WHEN v.kind = 'stranger' THEN s.speed_factor ELSE 1 END AS thoi_luong_s
      FROM visits v JOIN sessions s USING (session_id)) t
JOIN cameras c USING (camera_id)
LEFT JOIN persons p USING (person_id);

-- Tổng hợp theo ngày (bỏ các phiên test có speed > 1)
CREATE VIEW v_daily_summary AS
SELECT date(bat_dau) AS ngay,
       sum(kind = 'known')    AS luot_nguoi_quen,
       sum(kind = 'stranger') AS luot_nguoi_la,
       sum(muc_cao_nhat = 2)  AS luot_muc_2,
       sum(muc_cao_nhat = 3)  AS luot_muc_3
FROM v_visit_history
WHERE speed_factor = 1
GROUP BY date(bat_dau);

-- Độ trễ Telegram
CREATE VIEW v_telegram_latency AS
SELECT kind,
       count(*)                              AS so_tin,
       sum(success = 0)                      AS so_tin_loi,
       round(avg(CASE WHEN success=1 THEN net_ms END))   AS tb_gui_ms,
       max(CASE WHEN success=1 THEN net_ms END)          AS max_gui_ms,
       round(avg(CASE WHEN success=1 THEN total_ms END)) AS tb_tong_ms,
       max(CASE WHEN success=1 THEN total_ms END)        AS max_tong_ms,
       sum(success=1 AND total_ms < 3000)    AS so_tin_duoi_3s
FROM notifications
WHERE success IS NOT NULL
GROUP BY kind;

-- Độ chính xác (chỉ tính các lượt đã được chấm lại)
--   FAR: người lạ bị nhận thành người quen
--   FRR: người quen bị nhận thành người lạ
--   Nhận nhầm người quen A thành người quen B được đếm riêng
CREATE VIEW v_recognition_accuracy AS
SELECT sum(review_label='stranger') AS so_luot_nguoi_la_that,
       sum(review_label='known')    AS so_luot_nguoi_quen_that,
       round(100.0 * sum(review_label='stranger' AND kind='known')
             / nullif(sum(review_label='stranger'),0), 2) AS far_pct,
       round(100.0 * sum(review_label='known' AND kind='stranger')
             / nullif(sum(review_label='known'),0), 2)    AS frr_pct,
       sum(review_label='known' AND kind='known' AND person_id <> truth_person_id) AS nham_ten,
       sum(review_label='false_detection') AS phat_hien_sai,
       round(100.0 * sum((review_label='stranger' AND kind='stranger') OR
                         (review_label='known' AND kind='known' AND person_id = truth_person_id))
             / nullif(sum(review_label IN ('known','stranger')),0), 2) AS do_chinh_xac_pct
FROM visits
WHERE review_label IS NOT NULL;

-- Tỷ lệ hoạt động của từng phiên đã kết thúc
-- (giả định các sự cố camera/Wi-Fi không chồng thời gian lên nhau)
CREATE VIEW v_session_uptime AS
SELECT s.session_id,
       (s.ended_at_ms - s.started_at_ms)/1000.0 AS tong_s,
       coalesce(sum(coalesce(e.recovered_at_ms, s.ended_at_ms) - e.started_at_ms),0)/1000.0 AS mat_ket_noi_s,
       round(100.0 * (1 - coalesce(sum(coalesce(e.recovered_at_ms, s.ended_at_ms) - e.started_at_ms),0)*1.0
             / nullif(s.ended_at_ms - s.started_at_ms,0)), 2) AS uptime_pct,
       max(e.recovered_at_ms - e.started_at_ms)/1000.0 AS phuc_hoi_lau_nhat_s
FROM sessions s
LEFT JOIN system_events e
       ON e.session_id = s.session_id AND e.event_type IN ('camera_lost','wifi_lost')
WHERE s.ended_at_ms IS NOT NULL
GROUP BY s.session_id;
