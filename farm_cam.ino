// ESP32-CAM (AI-Thinker) drone pod firmware
// Takes a photo every INTERVAL_MS and POSTs it to the laptop. Auto-reconnects Wi-Fi.
// Arduino IDE: Board = "AI Thinker ESP32-CAM", Partition = "Huge APP", PSRAM = Enabled.

#include "esp_camera.h"
#include <WiFi.h>
#include <HTTPClient.h>

// ======== EDIT THESE ========
const char* WIFI_SSID  = "FarmNet";                         // phone hotspot / router (2.4 GHz!)
const char* WIFI_PASS  = "12345678";
const char* SERVER_URL = "http://192.168.43.100:5000/upload"; // laptop IP on that same network
const uint32_t INTERVAL_MS = 1500;                          // one photo every 1.5 s
// ============================

// AI-Thinker ESP32-CAM pin map
#define PWDN_GPIO_NUM   32
#define RESET_GPIO_NUM  -1
#define XCLK_GPIO_NUM    0
#define SIOD_GPIO_NUM   26
#define SIOC_GPIO_NUM   27
#define Y9_GPIO_NUM     35
#define Y8_GPIO_NUM     34
#define Y7_GPIO_NUM     39
#define Y6_GPIO_NUM     36
#define Y5_GPIO_NUM     21
#define Y4_GPIO_NUM     19
#define Y3_GPIO_NUM     18
#define Y2_GPIO_NUM      5
#define VSYNC_GPIO_NUM  25
#define HREF_GPIO_NUM   23
#define PCLK_GPIO_NUM   22
#define LED_PIN         33   // small red LED, active LOW
#define FLASH_PIN        4   // bright white LED, keep OFF

uint32_t offlineSince = 0;

bool connectWiFi(uint32_t timeoutMs) {
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);          // avoids latency spikes
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < timeoutMs) delay(250);
  return WiFi.status() == WL_CONNECTED;
}

void setup() {
  Serial.begin(115200);
  pinMode(FLASH_PIN, OUTPUT); digitalWrite(FLASH_PIN, LOW);
  pinMode(LED_PIN, OUTPUT);   digitalWrite(LED_PIN, HIGH);

  camera_config_t c = {};
  c.ledc_channel = LEDC_CHANNEL_0;
  c.ledc_timer   = LEDC_TIMER_0;
  c.pin_d0 = Y2_GPIO_NUM; c.pin_d1 = Y3_GPIO_NUM; c.pin_d2 = Y4_GPIO_NUM; c.pin_d3 = Y5_GPIO_NUM;
  c.pin_d4 = Y6_GPIO_NUM; c.pin_d5 = Y7_GPIO_NUM; c.pin_d6 = Y8_GPIO_NUM; c.pin_d7 = Y9_GPIO_NUM;
  c.pin_xclk = XCLK_GPIO_NUM; c.pin_pclk = PCLK_GPIO_NUM;
  c.pin_vsync = VSYNC_GPIO_NUM; c.pin_href = HREF_GPIO_NUM;
  c.pin_sccb_sda = SIOD_GPIO_NUM; c.pin_sccb_scl = SIOC_GPIO_NUM;   // older cores: pin_sscb_sda / pin_sscb_scl
  c.pin_pwdn = PWDN_GPIO_NUM; c.pin_reset = RESET_GPIO_NUM;
  c.xclk_freq_hz = 20000000;
  c.pixel_format = PIXFORMAT_JPEG;
  c.frame_size   = FRAMESIZE_SVGA;     // 800x600: good speed/quality trade-off
  c.jpeg_quality = 10;                 // lower number = better quality
  c.fb_count     = 2;
  c.fb_location  = CAMERA_FB_IN_PSRAM;
  c.grab_mode    = CAMERA_GRAB_LATEST;

  if (esp_camera_init(&c) != ESP_OK) {
    Serial.println("Camera init failed, restarting");
    delay(2000); ESP.restart();
  }
  sensor_t* s = esp_camera_sensor_get();
  s->set_whitebal(s, 1);
  s->set_awb_gain(s, 1);
  // s->set_vflip(s, 1);  s->set_hmirror(s, 1);   // uncomment if the image is upside down

  for (int i = 0; i < 3; i++) {        // discard first frames (auto-exposure settling)
    camera_fb_t* fb = esp_camera_fb_get();
    if (fb) esp_camera_fb_return(fb);
  }
  connectWiFi(20000);
  Serial.println(WiFi.localIP());
}

void loop() {
  uint32_t t0 = millis();

  if (WiFi.status() != WL_CONNECTED) {
    if (offlineSince == 0) offlineSince = millis();
    WiFi.disconnect();
    if (!connectWiFi(10000)) {
      if (millis() - offlineSince > 60000) ESP.restart();   // stuck offline -> reboot
      return;
    }
  }
  offlineSince = 0;

  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) return;

  HTTPClient http;
  http.setTimeout(4000);
  http.begin(SERVER_URL);
  http.addHeader("Content-Type", "image/jpeg");
  int code = http.POST(fb->buf, fb->len);
  esp_camera_fb_return(fb);
  http.end();

  digitalWrite(LED_PIN, code == 200 ? LOW : HIGH);   // LED on = last upload OK
  Serial.printf("upload -> %d\n", code);

  int32_t wait = (int32_t)INTERVAL_MS - (int32_t)(millis() - t0);
  if (wait > 0) delay(wait);
}
