
"""
═══════════════════════════════════════════════════════════════════════════
MQTT HANDLER - Updated for ESP32 Multi-Gas Format + 5-min History Cache
═══════════════════════════════════════════════════════════════════════════

ESP32 publishes every 10 seconds to "sensors/airquality":
{
  "device_id": "ESP32_School_Monitor",
  "message_number": 135,
  "timestamp": 1386000,
  "readings": {
    "pm2_5": 8.1, "pm10": 56.0,
    "co_ugm3": 403.1, "no2_ugm3": 200.0,
    "so2_ugm3": 153.6, "o3_ugm3": 57.6,
    "temperature": 32.3, "humidity": 61.0,
    "pressure_msl_hpa": 1013.25, "cloud_cover_percent": 50.0,
    "dust_ugm3": 8.1
  },
  "metadata": { ... }
}

Cache logic:
  - Keep last 30 readings in memory (5 min × 10s interval)
  - After 30 readings → trigger prediction engine
  - Expose latest_reading + cache for API / WebSocket

Author: Stuteelekha Patnaik
Date: April 2026
═══════════════════════════════════════════════════════════════════════════
"""

import paho.mqtt.client as mqtt
import json
import threading
from collections import deque
from datetime import datetime
from database import Database


class MQTTHandler:
    """
    Subscribes to ESP32 air quality data via MQTT.
    Parses the multi-gas JSON, caches 5 minutes of history,
    and triggers prediction after the cache window fills.
    """

    CACHE_SIZE = 30          # 30 readings × 10s = 5 minutes
    TOPIC = "sensors/airquality"

    def __init__(self, broker="localhost", port=1883):
        self.broker = broker
        self.port = port
        self.db = Database()

        # ── MQTT client (compatible with paho-mqtt v1.x and v2.x) ────
        try:
            self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION1)
        except AttributeError:
            self.client = mqtt.Client()  # paho-mqtt v1.x
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.on_disconnect = self._on_disconnect

        # ── State ─────────────────────────────────────────────────────
        self.connected = False
        self.latest_reading = None          # most recent parsed dict
        self.cache = deque(maxlen=self.CACHE_SIZE)
        self.message_count = 0

        # ── Callbacks that external code can register ────────────────
        #    on_new_reading(data_dict)   — called on every message
        #    on_cache_full(cache_list)   — called when cache hits 30
        self._on_new_reading_cb = None
        self._on_cache_full_cb = None

    # ──────────────────────────────────────────────────────────────────
    #  PUBLIC: register callbacks
    # ──────────────────────────────────────────────────────────────────

    def on_new_reading(self, callback):
        """Register callback for every new ESP32 reading"""
        self._on_new_reading_cb = callback

    def on_cache_full(self, callback):
        """Register callback when 5-min cache fills (30 readings)"""
        self._on_cache_full_cb = callback

    # ──────────────────────────────────────────────────────────────────
    #  MQTT CALLBACKS
    # ──────────────────────────────────────────────────────────────────

    def _on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            print("  ✅ Connected to MQTT Broker!")
            self.connected = True
            self.client.subscribe(self.TOPIC)
            print(f"  📡 Subscribed to: {self.TOPIC}")
        else:
            print(f"  ❌ MQTT connect failed, code {rc}")
            self.connected = False

    def _on_disconnect(self, client, userdata, rc):
        print("  ⚠️  Disconnected from MQTT Broker")
        self.connected = False
        if rc != 0:
            print("  🔄 Unexpected disconnect — will auto-reconnect")

    def _on_message(self, client, userdata, msg):
        """
        Parse ESP32 multi-gas JSON → save to DB → cache → trigger prediction
        """
        try:
            payload = msg.payload.decode()
            data = json.loads(payload)

            sensor_name = data.get('device_id', 'ESP32')
            readings = data.get('readings', {})
            metadata = data.get('metadata', {})

            # ── Build normalised data dict ────────────────────────────
            sensor_data = {
                'pm25':        float(readings.get('pm2_5', 0)),
                'pm10':        float(readings.get('pm10', 0)),
                'co_ugm3':     float(readings.get('co_ugm3', 0)),
                'no2_ugm3':    float(readings.get('no2_ugm3', 0)),
                'so2_ugm3':    float(readings.get('so2_ugm3', 0)),
                'o3_ugm3':     float(readings.get('o3_ugm3', 0)),
                'temperature': float(readings.get('temperature', 0)),
                'humidity':    float(readings.get('humidity', 0)),
                'pressure':    float(readings.get('pressure_msl_hpa', 1013.25)),
                'cloud_cover': float(readings.get('cloud_cover_percent', 50)),
                'dust_ugm3':   float(readings.get('dust_ugm3', 0)),
                'timestamp':   datetime.now().isoformat(),
                'device_id':   sensor_name,
                'msg_num':     data.get('message_number', 0),
                'wifi_rssi':   metadata.get('wifi_rssi', 0),
                'uptime_sec':  metadata.get('uptime_sec', 0),
            }

            # ── Save to database ──────────────────────────────────────
            self.db.insert_sensor_reading(sensor_name, sensor_data)
            self.message_count += 1

            # ── Cache in memory ───────────────────────────────────────
            self.latest_reading = sensor_data
            self.cache.append(sensor_data)

            # ── Log ───────────────────────────────────────────────────
            cache_pct = len(self.cache) / self.CACHE_SIZE * 100
            print(f"\n  📨 #{self.message_count}  "
                  f"PM2.5={sensor_data['pm25']:.1f}  "
                  f"PM10={sensor_data['pm10']:.1f}  "
                  f"CO={sensor_data['co_ugm3']:.1f}  "
                  f"NO₂={sensor_data['no2_ugm3']:.1f}  "
                  f"SO₂={sensor_data['so2_ugm3']:.1f}  "
                  f"O₃={sensor_data['o3_ugm3']:.1f}  "
                  f"T={sensor_data['temperature']:.1f}°C  "
                  f"H={sensor_data['humidity']:.0f}%  "
                  f"[cache {len(self.cache)}/{self.CACHE_SIZE} = {cache_pct:.0f}%]")

            # ── Notify: every reading ─────────────────────────────────
            if self._on_new_reading_cb:
                try:
                    self._on_new_reading_cb(sensor_data)
                except Exception as e:
                    print(f"  ⚠️  on_new_reading callback error: {e}")

            # ── Notify: cache full (5 min reached) ───────────────────
            if len(self.cache) == self.CACHE_SIZE:
                print(f"\n  🔔 CACHE FULL — 5 minutes of data collected!")
                print(f"     Triggering prediction engine...")
                if self._on_cache_full_cb:
                    # Run in separate thread so MQTT loop isn't blocked
                    threading.Thread(
                        target=self._on_cache_full_cb,
                        args=(list(self.cache),),
                        daemon=True
                    ).start()

        except json.JSONDecodeError as e:
            print(f"  ❌ JSON decode error: {e}")
        except Exception as e:
            print(f"  ❌ Error processing message: {e}")
            import traceback
            traceback.print_exc()

    # ──────────────────────────────────────────────────────────────────
    #  CONNECTION MANAGEMENT
    # ──────────────────────────────────────────────────────────────────

    def connect(self):
        """Connect to MQTT broker"""
        try:
            print(f"  🔌 Connecting to MQTT broker at {self.broker}:{self.port}")
            self.client.connect(self.broker, self.port, 60)
            return True
        except Exception as e:
            print(f"  ❌ Connection error: {e}")
            return False

    def start(self):
        """Start listening for messages (blocking)"""
        if self.connect():
            print("  🎧 Listening for ESP32 sensor data...")
            print("     (Press Ctrl+C to stop)")
            try:
                self.client.loop_forever()
            except KeyboardInterrupt:
                print("\n  ⏹️  Stopped by user")
                self.stop()

    def start_non_blocking(self):
        """Start listening in background (non-blocking)"""
        if self.connect():
            print("  🎧 Starting background MQTT listener...")
            self.client.loop_start()
            return True
        return False

    def stop(self):
        """Stop MQTT client"""
        print("  🛑 Stopping MQTT client...")
        self.client.loop_stop()
        self.client.disconnect()

    # ──────────────────────────────────────────────────────────────────
    #  HELPERS for API
    # ──────────────────────────────────────────────────────────────────

    def get_latest(self):
        """Return the most recent reading dict (or None)"""
        return self.latest_reading

    def get_cache_list(self):
        """Return a copy of the current cache as a list"""
        return list(self.cache)

    def get_cache_progress(self):
        """Return (current_count, max_count, percent)"""
        n = len(self.cache)
        return n, self.CACHE_SIZE, round(n / self.CACHE_SIZE * 100, 1)


# ═══════════════════════════════════════════════════════════════════════════
# STANDALONE TEST
# ═══════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("=" * 60)
    print("MQTT HANDLER TEST — ESP32 Multi-Gas Format")
    print("=" * 60)
    print("\nMake sure:")
    print("  1. Mosquitto broker is running")
    print("  2. ESP32 is publishing to sensors/airquality")
    print()

    handler = MQTTHandler(broker="localhost", port=1883)

    # Example callbacks
    handler.on_new_reading(lambda d: None)     # silent
    handler.on_cache_full(lambda cache: print(f"  ★ Cache full! {len(cache)} readings ready"))

    handler.start()