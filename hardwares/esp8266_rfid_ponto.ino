#include <SPI.h>
#include <MFRC522.h>
#include <ESP8266WiFi.h>
#include <ESP8266HTTPClient.h>
#include <WiFiClient.h>
#include <WiFiClientSecureBearSSL.h>
#include <time.h>
#include "esp8266_secrets.h"

// ============================================================================
// CONFIGURAÇÕES DE REDE E API ECOVIEW
// ============================================================================
// Endpoint do Django EcoView (suporta automaticamente http:// ou https://)
const char* ECOVIEW_API_URL = "https://ecotecview.duckdns.org/api/ponto/";
const char* ECOVIEW_HOST = "ecotecview.duckdns.org";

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

BearSSL::X509List rootCA(ECOVIEW_ROOT_CA);

// ============================================================================
// PINAGEM RFID + BUZZER (NodeMCU / Wemos D1 mini)
// D1 = GPIO5 | D2 = GPIO4 | D8 = GPIO15
// ============================================================================
#define BUZZER_PIN 5   // D1
#define SS_PIN     15  // D8
#define RST_PIN    4   // D2

// Lógica invertida do buzzer ativo: LOW = liga, HIGH = desliga
#define BUZZER_ON  LOW
#define BUZZER_OFF HIGH

// ============================================================================
// CONSTANTES DE TEMPO E WATCHDOG
// ============================================================================
const uint16_t HTTP_TIMEOUT_MS = 10000;            // Timeout HTTP de 10 segundos
const unsigned long READ_COOLDOWN_MS = 3500;       // Debounce entre leituras
const unsigned long WIFI_CONNECT_TIMEOUT_MS = 15000;
const unsigned long WIFI_RETRY_INTERVAL_MS = 10000;
const time_t MIN_VALID_TIME = 1700000000;

MFRC522 mfrc522(SS_PIN, RST_PIN);

unsigned long lastReadAt = 0;
unsigned long lastWifiAttemptAt = 0;

// ============================================================================
// FEEDBACK SONORO NO BUZZER
// ============================================================================
void delaySeguro(unsigned long ms) {
  unsigned long inicio = millis();
  while (millis() - inicio < ms) {
    ESP.wdtFeed();
    yield();
    delay(10);
  }
}

void tocarBip(unsigned long duracaoMs) {
  digitalWrite(BUZZER_PIN, BUZZER_ON);
  delaySeguro(duracaoMs);
  digitalWrite(BUZZER_PIN, BUZZER_OFF);
}

// 1 bipe curto na leitura do cartão
void bipLeitura() {
  tocarBip(80);
}

// 1 bipe longo no sucesso HTTP 200
void bipSucesso() {
  delaySeguro(80);
  tocarBip(500);
}

// 4 bipes curtos em caso de erro
void bipErro() {
  delaySeguro(80);
  for (int i = 0; i < 4; i++) {
    tocarBip(80);
    if (i < 3) {
      delaySeguro(80);
    }
  }
}

String uidToHex(const byte* buffer, byte bufferSize) {
  String uid = "";
  for (byte i = 0; i < bufferSize; i++) {
    if (buffer[i] < 0x10) {
      uid += "0";
    }
    uid += String(buffer[i], HEX);
  }
  uid.toUpperCase();
  return uid;
}

bool conectarWiFi() {
  if (WiFi.status() == WL_CONNECTED) {
    return true;
  }

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.persistent(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  Serial.print("[WIFI] Conectando");
  unsigned long inicio = millis();
  while (WiFi.status() != WL_CONNECTED && (millis() - inicio < WIFI_CONNECT_TIMEOUT_MS)) {
    delaySeguro(300);
    Serial.print('.');
  }
  Serial.println();

  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("[WIFI] Conectado! IP: ");
    Serial.println(WiFi.localIP());
    return true;
  }

  Serial.println("[WIFI] Falha ao conectar (nova tentativa automática em breve).");
  return false;
}

bool sincronizarHorario() {
  if (time(nullptr) >= MIN_VALID_TIME) {
    return true;
  }

  configTime(0, 0, "pool.ntp.org", "time.nist.gov");
  Serial.print("[NTP] Sincronizando horário");
  const unsigned long startedAt = millis();
  while (time(nullptr) < MIN_VALID_TIME && millis() - startedAt < 20000) {
    delaySeguro(250);
    Serial.print('.');
  }
  Serial.println();

  if (time(nullptr) < MIN_VALID_TIME) {
    Serial.println("[ERRO] NTP não sincronizou; HTTPS cancelado para manter a validação do certificado.");
    return false;
  }

  Serial.printf("[NTP] Horário sincronizado: %lu\n", static_cast<unsigned long>(time(nullptr)));
  return true;
}

void diagnosticarRede() {
  IPAddress serverIP;
  const int dnsResult = WiFi.hostByName(ECOVIEW_HOST, serverIP);
  Serial.printf("[NET] Heap livre: %u bytes\n", ESP.getFreeHeap());
  if (dnsResult == 1) {
    Serial.printf("[NET] DNS %s -> %s\n", ECOVIEW_HOST, serverIP.toString().c_str());
  } else {
    Serial.printf("[NET] Falha DNS para %s (resultado %d)\n", ECOVIEW_HOST, dnsResult);
  }
}

void diagnosticarTls(BearSSL::WiFiClientSecure& client, const char* contexto) {
  char error[160] = {};
  const int errorCode = client.getLastSSLError(error, sizeof(error));
  Serial.printf("[TLS] %s: erro BearSSL=%d, detalhe=%s, heap livre=%u bytes\n",
                contexto, errorCode, error[0] ? error : "sem detalhe",
                ESP.getFreeHeap());
}

void configurarClienteTls(BearSSL::WiFiClientSecure& client) {
  client.setTrustAnchors(&rootCA);
  client.setTimeout(HTTP_TIMEOUT_MS);
}

// ============================================================================
// COMUNICAÇÃO HTTP/HTTPS COM O ECOVIEW (/api/ponto/)
// ============================================================================
void verificarSaudeServidor() {
  if (WiFi.status() != WL_CONNECTED) {
    return;
  }

  String pingUrl = String(ECOVIEW_API_URL);
  pingUrl += (pingUrl.indexOf('?') >= 0) ? "&ping=1" : "?ping=1";
  diagnosticarRede();

  if (pingUrl.startsWith("https://") && !sincronizarHorario()) {
    return;
  }

  HTTPClient http;
  http.setTimeout(HTTP_TIMEOUT_MS);

  bool started = false;
  WiFiClient plainClient;
  WiFiClientSecure secureClient;

  if (pingUrl.startsWith("https://")) {
    configurarClienteTls(secureClient);
    started = http.begin(secureClient, pingUrl);
  } else {
    started = http.begin(plainClient, pingUrl);
  }

  if (!started) {
    Serial.println("[HEALTH] Não foi possível iniciar cliente HTTP para healthcheck.");
    return;
  }

  ESP.wdtFeed();
  int httpCode = http.GET();
  ESP.wdtFeed();

  if (httpCode <= 0 && pingUrl.startsWith("https://")) {
    diagnosticarTls(secureClient, "healthcheck");
  }
  Serial.printf("[HEALTH] GET %s -> HTTP %d (%s)\n", pingUrl.c_str(), httpCode, http.getString().c_str());
  http.end();
}

bool enviarPontoEcoView(const String& uid) {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[ERRO] Wi-Fi desconectado. Tentando reconectar...");
    if (!conectarWiFi()) {
      return false;
    }
  }

  String url = String(ECOVIEW_API_URL);
  diagnosticarRede();
  if (url.startsWith("https://") && !sincronizarHorario()) {
    return false;
  }

  HTTPClient http;
  http.setTimeout(HTTP_TIMEOUT_MS);

  bool started = false;
  WiFiClient plainClient;
  WiFiClientSecure secureClient;

  if (url.startsWith("https://")) {
    configurarClienteTls(secureClient);
    started = http.begin(secureClient, url);
  } else {
    started = http.begin(plainClient, url);
  }

  if (!started) {
    Serial.println("[ERRO] Falha ao inicializar conexão HTTP com o EcoView.");
    return false;
  }

  http.addHeader("Content-Type", "application/json");
  if (strlen(ECOVIEW_API_KEY) > 0) {
    http.addHeader("X-API-KEY", ECOVIEW_API_KEY);
  }

  String payload = "{\"uid\":\"" + uid + "\"}";

  ESP.wdtFeed();
  int httpCode = http.POST(payload);
  ESP.wdtFeed();

  if (httpCode <= 0 && url.startsWith("https://")) {
    diagnosticarTls(secureClient, "POST ponto");
  }
  String response = (httpCode > 0) ? http.getString() : http.errorToString(httpCode);
  Serial.printf("[API] POST %s -> HTTP %d\n", url.c_str(), httpCode);
  Serial.printf("[API] Resposta: %s\n", response.c_str());

  http.end();
  return httpCode == HTTP_CODE_OK;
}

// ============================================================================
// SETUP & LOOP PRINCIPAL
// ============================================================================
void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println("\n=== EcoView Leitor RFID de Ponto (ESP8266) ===");

  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, BUZZER_OFF);

  ESP.wdtEnable(WDTO_8S);

  SPI.begin();
  mfrc522.PCD_Init();
  Serial.println("[RFID] Módulo MFRC522 inicializado.");

  if (conectarWiFi()) {
    verificarSaudeServidor();
  }

  Serial.println("[PRONTO] Aproxime o cartão RFID do leitor...");
}

void loop() {
  ESP.wdtFeed();

  if (WiFi.status() != WL_CONNECTED) {
    unsigned long agora = millis();
    if (agora - lastWifiAttemptAt >= WIFI_RETRY_INTERVAL_MS) {
      lastWifiAttemptAt = agora;
      conectarWiFi();
    }
  }

  if (!mfrc522.PICC_IsNewCardPresent()) {
    delay(20);
    return;
  }

  if (!mfrc522.PICC_ReadCardSerial()) {
    delay(20);
    return;
  }

  unsigned long now = millis();
  if (now - lastReadAt < READ_COOLDOWN_MS) {
    mfrc522.PICC_HaltA();
    mfrc522.PCD_StopCrypto1();
    return;
  }

  String uid = uidToHex(mfrc522.uid.uidByte, mfrc522.uid.size);
  Serial.printf("[RFID] Cartão lido: %s\n", uid.c_str());

  // 1 bipe curto na leitura do cartão
  bipLeitura();

  bool sucesso = enviarPontoEcoView(uid);
  if (sucesso) {
    Serial.println("[OK] Ponto registrado com sucesso no EcoView.");
    bipSucesso(); // 1 bipe longo no sucesso HTTP 200
  } else {
    Serial.println("[ERRO] Falha ao registrar ponto no EcoView.");
    bipErro();    // 4 bipes curtos em caso de erro
  }

  lastReadAt = millis();

  mfrc522.PICC_HaltA();
  mfrc522.PCD_StopCrypto1();
  delaySeguro(200);
}
