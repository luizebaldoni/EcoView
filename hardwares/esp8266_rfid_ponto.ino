#include <SPI.h>
#include <MFRC522.h>
#include <ESP8266WiFi.h>
#include <WiFiClientSecureBearSSL.h>
#include <ESP8266HTTPClient.h>
#include <time.h>

// ======================
// CONFIGURAÇÕES DE REDE
// ======================
const char* WIFI_SSID = "SUA_REDE_WIFI";
const char* WIFI_PASSWORD = "SUA_SENHA_WIFI";

// HTTPS do domínio: o certificado é validado pela CA raiz ISRG Root X1 abaixo.
const char* ECOVIEW_API_URL = "https://ecotecview.duckdns.org/api/ponto/";
const char* ECOVIEW_API_KEY = "replace-with-a-long-random-shared-key";

static const char ECOVIEW_ROOT_CA[] PROGMEM = R"EOF(
-----BEGIN CERTIFICATE-----
MIIFazCCA1OgAwIBAgIRAIIQz7DSQONZRGPgu2OCiwAwDQYJKoZIhvcNAQELBQAw
TzELMAkGA1UEBhMCVVMxKTAnBgNVBAoTIEludGVybmV0IFNlY3VyaXR5IFJlc2Vh
cmNoIEdyb3VwMRUwEwYDVQQDEwxJU1JHIFJvb3QgWDEwHhcNMTUwNjA0MTEwNDM4
WhcNMzUwNjA0MTEwNDM4WjBPMQswCQYDVQQGEwJVUzEpMCcGA1UEChMgSW50ZXJu
ZXQgU2VjdXJpdHkgUmVzZWFyY2ggR3JvdXAxFTATBgNVBAMTDElTUkcgUm9vdCBY
MTCCAiIwDQYJKoZIhvcNAQEBBQADggIPADCCAgoCggIBAK3oJHP0FDfzm54rVygc
h77ct984kIxuPOZXoHj3dcKi/vVqbvYATyjb3miGbESTtrFj/RQSa78f0uoxmyF+
0TM8ukj13Xnfs7j/EvEhmkvBioZxaUpmZmyPfjxwv60pIgbz5MDmgK7iS4+3mX6U
A5/TR5d8mUgjU+g4rk8Kb4Mu0UlXjIB0ttov0DiNewNwIRt18jA8+o+u3dpjq+sW
T8KOEUt+zwvo/7V3LvSye0rgTBIlDHCNAymg4VMk7BPZ7hm/ELNKjD+Jo2FR3qyH
B5T0Y3HsLuJvW5iB4YlcNHlsdu87kGJ55tukmi8mxdAQ4Q7e2RCOFvu396j3x+UC
B5iPNgiV5+I3lg02dZ77DnKxHZu8A/lJBdiB3QW0KtZB6awBdpUKD9jf1b0SHzUv
KBds0pjBqAlkd25HN7rOrFleaJ1/ctaJxQZBKT5ZPt0m9STJEadao0xAH0ahmbWn
OlFuhjuefXKnEgV4We0+UXgVCwOPjdAvBbI+e0ocS3MFEvzG6uBQE3xDk3SzynTn
jh8BCNAw1FtxNrQHusEwMFxIt4I7mKZ9YIqioymCzLq9gwQbooMDQaHWBfEbwrbw
qHyGO0aoSCqI3Haadr8faqU9GY/rOPNk3sgrDQoo//fb4hVC1CLQJ13hef4Y53CI
rU7m2Ys6xt0nUW7/vGT1M0NPAgMBAAGjQjBAMA4GA1UdDwEB/wQEAwIBBjAPBgNV
HRMBAf8EBTADAQH/MB0GA1UdDgQWBBR5tFnme7bl5AFzgAiIyBpY9umbbjANBgkq
hkiG9w0BAQsFAAOCAgEAVR9YqbyyqFDQDLHYGmkgJykIrGF1XIpu+ILlaS/V9lZL
ubhzEFnTIZd+50xx+7LSYK05qAvqFyFWhfFQDlnrzuBZ6brJFe+GnY+EgPbk6ZGQ
3BebYhtF8GaV0nxvwuo77x/Py9auJ/GpsMiu/X1+mvoiBOv/2X/qkSsisRcOj/KK
NFtY2PwByVS5uCbMiogziUwthDyC3+6WVwW6LLv3xLfHTjuCvjHIInNzktHCgKQ5
ORAzI4JMPJ+GslWYHb4phowim57iaztXOoJwTdwJx4nLCgdNbOhdjsnvzqvHu7Ur
TkXWStAmzOVyyghqpZXjFaH3pO3JLF+l+/+sKAIuvtd7u+Nxe5AW0wdeRlN8NwdC
jNPElpzVmbUq4JUagEiuTDkHzsxHpFKVK7q4+63SM1N95R1NbdWhscdCb+ZAJzVc
oyi3B43njTOQ5yOf+1CceWxG1bQVs5ZufpsMljq4Ui0/1lvh+wjChP4kqKOJ2qxq
4RgqsahDYVvTH9w7jXbyLeiNdd8XM2w9U/t7y0Ff/9yi0GE44Za4rF2LN9d11TPA
mRGunUHBcnWEvgJBQl9nJEiU0Zsnvgc/ubhPgXRR4Xq37Z0j4r7g1SgEEzwxA57d
emyPxgcYxn/eR44/KJ4EBs+lVDR3veyJm+kXQ99b21/+jh5Xos1AnX5iItreGCc=
-----END CERTIFICATE-----
)EOF";

// ======================
// PINAGEM RFID + BUZZER
// ======================
// ESP8266 NodeMCU/Wemos D1 mini
// D1 = GPIO5 | D2 = GPIO4 | D8 = GPIO15
#define BUZZER_PIN 5   // D1
#define SS_PIN 15      // D8
#define RST_PIN 4      // D2

MFRC522 mfrc522(SS_PIN, RST_PIN);
BearSSL::WiFiClientSecure secureClient;
BearSSL::X509List rootCA(ECOVIEW_ROOT_CA);

// Evita múltiplas leituras seguidas do mesmo cartão
unsigned long lastReadAt = 0;
const unsigned long READ_COOLDOWN_MS = 3500;
const time_t MIN_VALID_TIME = 1700000000;

String uidToHex(const byte *buffer, byte bufferSize) {
  String uid = "";
  for (byte i = 0; i < bufferSize; i++) {
    if (buffer[i] < 0x10) uid += "0";
    uid += String(buffer[i], HEX);
  }
  uid.toUpperCase();
  return uid;
}

void emitirBip() {
  // Lógica invertida: LOW = liga, HIGH = desliga
  digitalWrite(BUZZER_PIN, LOW);
  delay(100);
  digitalWrite(BUZZER_PIN, HIGH);
}

bool sincronizarHorario() {
  if (time(nullptr) >= MIN_VALID_TIME) {
    return true;
  }

  configTime(0, 0, "pool.ntp.org", "time.nist.gov");
  Serial.print("[NTP] Sincronizando horário");
  const unsigned long startedAt = millis();
  while (time(nullptr) < MIN_VALID_TIME && millis() - startedAt < 20000) {
    delay(250);
    Serial.print('.');
  }
  Serial.println();

  if (time(nullptr) < MIN_VALID_TIME) {
    Serial.println("[ERRO] Horário indisponível; não é possível validar o certificado HTTPS.");
    return false;
  }
  return true;
}

bool enviarUIDParaServidor(const String& uid) {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[ERRO] Wi-Fi desconectado.");
    return false;
  }

  if (!sincronizarHorario()) {
    return false;
  }

  HTTPClient http;
  if (!http.begin(secureClient, ECOVIEW_API_URL)) {
    Serial.println("[ERRO] Falha ao iniciar HTTP client para o servidor Django.");
    return false;
  }

  http.setTimeout(15000);
  http.addHeader("Content-Type", "text/plain");
  http.addHeader("X-API-KEY", ECOVIEW_API_KEY);
  int httpCode = http.POST(uid);
  String response = http.getString();

  Serial.printf("[HTTP] Código: %d\n", httpCode);
  Serial.printf("[HTTP] Resposta: %s\n", response.c_str());

  http.end();
  return httpCode > 0 && httpCode < 400;
}

void conectarWiFi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  Serial.print("Conectando ao Wi-Fi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print('.');
  }
  Serial.println();
  Serial.print("Wi-Fi conectado. IP: ");
  Serial.println(WiFi.localIP());
}

void setup() {
  Serial.begin(115200);
  delay(300);

  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, HIGH); // silêncio no boot

  SPI.begin();
  mfrc522.PCD_Init();

  secureClient.setTrustAnchors(&rootCA);
  conectarWiFi();
  sincronizarHorario();
  Serial.println("Aproxime o cartão RFID do leitor...");
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) {
    conectarWiFi();
  }

  // Aguarda um cartão novo
  if (!mfrc522.PICC_IsNewCardPresent()) {
    return;
  }

  if (!mfrc522.PICC_ReadCardSerial()) {
    return;
  }

  unsigned long now = millis();
  if (now - lastReadAt < READ_COOLDOWN_MS) {
    mfrc522.PICC_HaltA();
    mfrc522.PCD_StopCrypto1();
    return;
  }

  String uid = uidToHex(mfrc522.uid.uidByte, mfrc522.uid.size);
  Serial.print("UID lido: ");
  Serial.println(uid);

  emitirBip();

  bool okServidor = enviarUIDParaServidor(uid);

  if (okServidor) {
    Serial.println("[OK] Ponto enviado ao servidor com sucesso.");
  } else {
    Serial.println("[ERRO] Falha ao enviar ponto ao servidor.");
  }

  if (okServidor) {
    lastReadAt = now;
  }

  // Finaliza a comunicação com o cartão
  mfrc522.PICC_HaltA();
  mfrc522.PCD_StopCrypto1();

  delay(250);
}
