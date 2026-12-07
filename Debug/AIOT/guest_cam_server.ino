// ESP32-S3-CAM (N16R8) + OV2640 -> server ảnh cho web demo Guest Tracking
// Board: ESP32S3 Dev Module | PSRAM: OPI PSRAM | Flash 16MB
//   http://<IP>/capture   : 1 ảnh JPEG (web demo dùng cái này, có CORS)
//   http://<IP>:81/stream : MJPEG stream để xem nhanh bằng trình duyệt

#include "esp_camera.h"
#include <WiFi.h>
#include "esp_http_server.h"

const char* WIFI_SSID = "";
const char* WIFI_PASS = "";

// ===== Pinout (đã đối chiếu với board) =====
#define PWDN_GPIO_NUM   -1
#define RESET_GPIO_NUM  -1
#define XCLK_GPIO_NUM   15
#define SIOD_GPIO_NUM    4
#define SIOC_GPIO_NUM    5
#define Y9_GPIO_NUM     16
#define Y8_GPIO_NUM     17
#define Y7_GPIO_NUM     18
#define Y6_GPIO_NUM     12
#define Y5_GPIO_NUM     10
#define Y4_GPIO_NUM      8
#define Y3_GPIO_NUM      9
#define Y2_GPIO_NUM     11
#define VSYNC_GPIO_NUM   6
#define HREF_GPIO_NUM    7
#define PCLK_GPIO_NUM   13

// QVGA 320x240 cho độ trễ thấp. Muốn nét hơn thử FRAMESIZE_VGA (640x480).
#define FRAME_SIZE FRAMESIZE_QVGA

httpd_handle_t httpMain = NULL;
httpd_handle_t httpStream = NULL;

bool initCamera() {
  camera_config_t c = {};
  c.ledc_channel = LEDC_CHANNEL_0;
  c.ledc_timer   = LEDC_TIMER_0;
  c.pin_d0 = Y2_GPIO_NUM; c.pin_d1 = Y3_GPIO_NUM;
  c.pin_d2 = Y4_GPIO_NUM; c.pin_d3 = Y5_GPIO_NUM;
  c.pin_d4 = Y6_GPIO_NUM; c.pin_d5 = Y7_GPIO_NUM;
  c.pin_d6 = Y8_GPIO_NUM; c.pin_d7 = Y9_GPIO_NUM;
  c.pin_xclk = XCLK_GPIO_NUM;
  c.pin_pclk = PCLK_GPIO_NUM;
  c.pin_vsync = VSYNC_GPIO_NUM;
  c.pin_href = HREF_GPIO_NUM;
  c.pin_sccb_sda = SIOD_GPIO_NUM;
  c.pin_sccb_scl = SIOC_GPIO_NUM;
  c.pin_pwdn = PWDN_GPIO_NUM;
  c.pin_reset = RESET_GPIO_NUM;
  c.xclk_freq_hz = 20000000;
  c.pixel_format = PIXFORMAT_JPEG;
  c.frame_size   = FRAME_SIZE;
  c.jpeg_quality = 12;                 // 10-63, số nhỏ = đẹp hơn nhưng file nặng hơn
  c.fb_count     = 2;
  c.fb_location  = CAMERA_FB_IN_PSRAM;
  c.grab_mode    = CAMERA_GRAB_LATEST; // luôn lấy khung hình mới nhất, giảm độ trễ

  esp_err_t err = esp_camera_init(&c);
  if (err != ESP_OK) {
    Serial.printf("Camera init failed: 0x%x\n", err);
    return false;
  }
  sensor_t* s = esp_camera_sensor_get();
  s->set_vflip(s, 0);
  s->set_hmirror(s, 0);
  return true;
}

static esp_err_t capture_handler(httpd_req_t* req) {
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) { httpd_resp_send_500(req); return ESP_FAIL; }
  httpd_resp_set_type(req, "image/jpeg");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");   // cho phép web demo đọc ảnh
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  esp_err_t r = httpd_resp_send(req, (const char*)fb->buf, fb->len);
  esp_camera_fb_return(fb);
  return r;
}

static esp_err_t stream_handler(httpd_req_t* req) {
  httpd_resp_set_type(req, "multipart/x-mixed-replace;boundary=frame");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  char part[64];
  while (true) {
    camera_fb_t* fb = esp_camera_fb_get();
    if (!fb) return ESP_FAIL;
    esp_err_t r = httpd_resp_send_chunk(req, "--frame\r\nContent-Type: image/jpeg\r\n", HTTPD_RESP_USE_STRLEN);
    if (r == ESP_OK) {
      size_t n = snprintf(part, sizeof(part), "Content-Length: %u\r\n\r\n", (unsigned)fb->len);
      r = httpd_resp_send_chunk(req, part, n);
    }
    if (r == ESP_OK) r = httpd_resp_send_chunk(req, (const char*)fb->buf, fb->len);
    if (r == ESP_OK) r = httpd_resp_send_chunk(req, "\r\n", 2);
    esp_camera_fb_return(fb);
    if (r != ESP_OK) break;
  }
  return ESP_OK;
}

void startServers() {
  httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
  cfg.server_port = 80;
  httpd_uri_t cap = { "/capture", HTTP_GET, capture_handler, NULL };
  if (httpd_start(&httpMain, &cfg) == ESP_OK) {
    httpd_register_uri_handler(httpMain, &cap);
  }

  // Stream chạy cổng riêng để không chặn /capture
  cfg.server_port = 81;
  cfg.ctrl_port += 1;
  httpd_uri_t str = { "/stream", HTTP_GET, stream_handler, NULL };
  if (httpd_start(&httpStream, &cfg) == ESP_OK) {
    httpd_register_uri_handler(httpStream, &str);
  }
}

void setup() {
  Serial.begin(115200);
  delay(1000);

  if (!initCamera()) return;

  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);                // tắt ngủ Wi-Fi để giảm độ trễ
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("Dang ket noi WiFi");
  while (WiFi.status() != WL_CONNECTED) { delay(500); Serial.print("."); }
  Serial.printf("\nIP: %s\n", WiFi.localIP().toString().c_str());
  Serial.printf("Capture: http://%s/capture\n", WiFi.localIP().toString().c_str());
  Serial.printf("Stream : http://%s:81/stream\n", WiFi.localIP().toString().c_str());

  startServers();
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) {
    WiFi.disconnect();
    WiFi.reconnect();
    delay(3000);
  }
  delay(1000);
}
