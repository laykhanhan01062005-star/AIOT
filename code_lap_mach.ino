/*
 * pir_lcd.ino - ESP32-S3-CAM + PIR HC-SR501 + LCD 16x2 I2C
 * Đồ án Guest Tracking Camera
 *
 * - PIR báo HIGH (có người chuyển động trong vùng quét) -> LCD: "Person IN"
 * - PIR báo LOW  (không có)                              -> LCD: "No Person"
 *
 * LƯU Ý: PIR KHÔNG đo được khoảng cách. Tầm xa tối đa ~7 m được đặt bằng
 * cách vặn núm Sx trên module PIR, không phải bằng code.
 *
 * Thư viện cần cài (Library Manager): "LiquidCrystal I2C" của Frank de Brabander
 * Board: ESP32S3 Dev Module (giữ nguyên các tùy chọn Tools đã dùng cho camera)
 */

#include <Wire.h>
#include <LiquidCrystal_I2C.h>

// ---------------- Chân kết nối ----------------
// Không dùng chân 4, 5 (camera đang dùng làm I2C riêng), 35-37 (PSRAM),
// 0/3/45/46 (chân khởi động), 19/20 (USB).
const int PIN_PIR = 14;   // OUT của PIR
const int PIN_SDA = 21;   // SDA của LCD
const int PIN_SCL = 47;   // SCL của LCD

// Địa chỉ I2C của LCD: thường là 0x27, một số module là 0x3F.
// Code sẽ tự quét và dùng địa chỉ tìm thấy.
uint8_t LCD_ADDR = 0x27;

const unsigned long PIR_WARMUP_MS = 60000;  // PIR cần ~30-60 s để ổn định sau khi cấp nguồn
const unsigned long DEBOUNCE_MS   = 200;    // bỏ qua nhiễu ngắn hơn 0,2 s

LiquidCrystal_I2C *lcd = nullptr;

void showLine(uint8_t row, const char *text) {
  lcd->setCursor(0, row);
  lcd->print("                ");   // xóa dòng (16 ô)
  lcd->setCursor(0, row);
  lcd->print(text);
}

// Quét bus I2C, trả về địa chỉ đầu tiên tìm thấy (0 nếu không có)
uint8_t scanI2C() {
  uint8_t found = 0;
  Serial.println("Quet I2C...");
  for (uint8_t a = 1; a < 127; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      Serial.printf("  Tim thay thiet bi o 0x%02X\n", a);
      if (!found) found = a;
    }
  }
  if (!found) Serial.println("  Khong thay thiet bi I2C nao -> kiem tra day SDA/SCL, nguon LCD");
  return found;
}

// ---------------- Chương trình chính ----------------
int  lastStable = -1;          // trạng thái đang hiển thị (-1 = chưa có)
int  lastRaw    = LOW;
unsigned long rawChangedAt = 0;
unsigned long bootAt = 0;

void setup() {
  Serial.begin(115200);
  delay(300);
  Serial.println("\n=== PIR + LCD I2C ===");

  pinMode(PIN_PIR, INPUT_PULLDOWN);  // kéo xuống để chân không "lơ lửng" khi chưa nối PIR

  Wire.begin(PIN_SDA, PIN_SCL);
  uint8_t addr = scanI2C();
  if (addr) LCD_ADDR = addr;
  Serial.printf("Dung dia chi LCD 0x%02X\n", LCD_ADDR);

  lcd = new LiquidCrystal_I2C(LCD_ADDR, 16, 2);
  lcd->init();
  lcd->backlight();

  showLine(0, "Guest Tracking");
  showLine(1, "PIR warm-up...");
  bootAt = millis();
}

void loop() {
  unsigned long now = millis();

  // 1) Chờ PIR ổn định sau khi cấp nguồn (đếm ngược trên LCD)
  if (now - bootAt < PIR_WARMUP_MS) {
    static unsigned long lastShow = 0;
    if (now - lastShow >= 1000) {
      lastShow = now;
      char buf[17];
      snprintf(buf, sizeof(buf), "PIR warm-up %2lus", (PIR_WARMUP_MS - (now - bootAt)) / 1000);
      showLine(1, buf);
    }
    return;
  }

  // 2) Đọc PIR và lọc nhiễu
  int raw = digitalRead(PIN_PIR);
  if (raw != lastRaw) { lastRaw = raw; rawChangedAt = now; }

  if (now - rawChangedAt >= DEBOUNCE_MS && raw != lastStable) {
    lastStable = raw;
    if (raw == HIGH) {
      showLine(1, "Person IN");
      Serial.printf("[%lu ms] PIR HIGH -> Person IN\n", now);
    } else {
      showLine(1, "No Person");
      Serial.printf("[%lu ms] PIR LOW  -> No Person\n", now);
    }
  }

  delay(20);
}