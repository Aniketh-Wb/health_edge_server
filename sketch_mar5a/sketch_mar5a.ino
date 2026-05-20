#include <WiFi.h>
#include <HTTPClient.h>
#include <OneWire.h>
#include <DallasTemperature.h>

const char* ssid = "AnikethChandra";
const char* password = "Aniketh@123";

const char* server = "http://192.168.137.1:5000/health";

#define ONE_WIRE_BUS 4

OneWire oneWire(ONE_WIRE_BUS);
DallasTemperature sensors(&oneWire);

void setup() {

  Serial.begin(115200);

  WiFi.begin(ssid, password);

  Serial.print("Connecting to WiFi");

  while (WiFi.status() != WL_CONNECTED)
  {
    delay(500);
    Serial.print(".");
  }

  Serial.println("\nWiFi Connected");

  sensors.begin();
}

void loop() {

  sensors.requestTemperatures();

  float temp = sensors.getTempCByIndex(0);

  Serial.print("Temperature: ");
  Serial.println(temp);

  if(WiFi.status()== WL_CONNECTED){

    HTTPClient http;

    http.begin(server);
    http.addHeader("Content-Type", "application/json");

    String json = "{\"temperature\":";
    json += temp;
    json += "}";

    int httpResponseCode = http.POST(json);

    Serial.print("Server Response: ");
    Serial.println(httpResponseCode);

    http.end();
  }

  delay(5000);
}