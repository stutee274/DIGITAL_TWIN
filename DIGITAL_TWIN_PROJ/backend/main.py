import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

"""
═══════════════════════════════════════════════════════════════════════════
MAIN.PY  -  Digital Twin Backend (LIVE)
═══════════════════════════════════════════════════════════════════════════

Starts three things in parallel:
  1. MQTT Handler   - listens on sensors/airquality, fills 5-min cache
  2. Scheduler      - triggers predictions + email alerts
  3. Flask + SocketIO - REST API + WebSocket for live dashboard

Flow:
  ESP32 (10s) -> MQTT -> Cache (30 readings = 5 min)
             -> auto-triggers Prediction Engine
             -> checks AlertManager -> sends emails if AQI >= 150
             -> broadcasts via WebSocket to dashboard

Run:
  cd DIGITAL_TWIN_PROJ/DIGITAL_TWIN_PROJ
  python backend/main.py

Author: Stuteelekha Patnaik
Date: April 2026
═══════════════════════════════════════════════════════════════════════════
"""

import os
import json
import threading
import time
from datetime import datetime

# Make sure backend/ is importable
sys.path.insert(0, os.path.dirname(__file__))

from flask import Flask, jsonify, request
from flask_cors import CORS
from flask_socketio import SocketIO, emit

from mqtt_handler import MQTTHandler
from prediction_engine import PredictionEngine
from scheduler import PredictionScheduler
from database import Database

# ═════════════════════════════════════════════════════════════════════════
#  FLASK APP SETUP
# ═════════════════════════════════════════════════════════════════════════

# Resolve absolute path to frontend/ so it works from ANY working directory
_backend_dir  = os.path.dirname(os.path.abspath(__file__))
_frontend_dir = os.path.normpath(os.path.join(_backend_dir, '..', 'frontend'))

app = Flask(
    __name__,
    static_folder=_frontend_dir,
    static_url_path=''
)
CORS(app)

# Register .glb MIME type so Flask serves it correctly
import mimetypes
mimetypes.add_type('model/gltf-binary', '.glb')
mimetypes.add_type('model/gltf+json',   '.gltf')

# WebSocket setup — threading mode (compatible with all platforms)
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')

# Shared singletons
db = Database()
engine = PredictionEngine()
mqtt = MQTTHandler(broker="localhost", port=1883)


# ═════════════════════════════════════════════════════════════════════════
#  WEBSOCKET EVENTS
# ═════════════════════════════════════════════════════════════════════════

@socketio.on('connect')
def handle_connect():
    print("  Client connected to WebSocket")
    emit('message', {'data': 'Connected to Digital Twin backend'})

@socketio.on('disconnect')
def handle_disconnect():
    print("  Client disconnected from WebSocket")


def broadcast_sensor_update(sensor_data):
    """Broadcast new sensor reading to all connected clients"""
    socketio.emit('sensor_update', sensor_data)


def broadcast_prediction_update(prediction_results):
    """Broadcast new prediction to all connected clients"""
    print("  Broadcasting prediction update via WebSocket")
    socketio.emit('prediction_update', {
        'nowcast': prediction_results.get('nowcast'),
        'predictions_6h': prediction_results.get('predictions_6h'),
        'hourly': prediction_results.get('hourly'),
        'timestamp': prediction_results.get('timestamp')
    })


# ═════════════════════════════════════════════════════════════════════════
#  REST API ENDPOINTS
# ═════════════════════════════════════════════════════════════════════════

@app.route('/')
def index():
    """Serve the Three.js dashboard"""
    return app.send_static_file('index.html')


# ── ENDPOINT 1: GET /api/sensors/current ──────────────────────────────

@app.route('/api/sensors/current', methods=['GET'])
def get_current_sensors():
    """Latest ESP32 sensor readings + nowcast AQI"""
    try:
        latest = mqtt.get_latest() or db.get_latest_reading()

        if not latest:
            return jsonify({"error": "No sensor data available", "status": "waiting"}), 404

        # Compute fresh nowcast
        nowcast = engine.run_nowcast(latest)

        device_id = latest.get('device_id', 'ESP32_School_Monitor')

        response = {
            device_id: {
                'pm25':        latest.get('pm25', 0),
                'pm10':        latest.get('pm10', 0),
                'co_ugm3':     latest.get('co_ugm3', 0),
                'no2_ugm3':    latest.get('no2_ugm3', 0),
                'so2_ugm3':    latest.get('so2_ugm3', 0),
                'o3_ugm3':     latest.get('o3_ugm3', 0),
                'temperature': latest.get('temperature', 0),
                'humidity':    latest.get('humidity', 0),
                'pressure':    latest.get('pressure', 1013.25),
                'cloud_cover': latest.get('cloud_cover', 50),
                'dust_ugm3':   latest.get('dust_ugm3', 0),
                'timestamp':   latest.get('timestamp', datetime.now().isoformat()),
            },
            'nowcast': nowcast,
            'status': 'online' if mqtt.connected else 'offline',
            'cache_progress': {
                'readings': mqtt.get_cache_progress()[0],
                'needed':   mqtt.get_cache_progress()[1],
                'percent':  mqtt.get_cache_progress()[2],
            },
            'timestamp': datetime.now().isoformat(),
        }

        return jsonify(response), 200

    except Exception as e:
        return jsonify({"error": str(e)}), 500


# Keep old path as alias
@app.route('/api/current', methods=['GET'])
def api_current():
    return get_current_sensors()


# ── ENDPOINT 2: GET /api/predictions ──────────────────────────────────

@app.route('/api/predictions', methods=['GET'])
def get_predictions():
    """Latest prediction (nowcast + 6h fusion + hourly)"""
    try:
        pred = db.get_latest_prediction()

        if not pred and scheduler.latest_results:
            pred = scheduler.latest_results

        if not pred:
            return jsonify({
                "error": "No predictions available yet",
                "status": "waiting",
                "cache_progress": {
                    'readings': mqtt.get_cache_progress()[0],
                    'needed':   mqtt.get_cache_progress()[1],
                    'percent':  mqtt.get_cache_progress()[2],
                }
            }), 404

        # Parse hourly_json if from DB
        hourly = {}
        if isinstance(pred.get('hourly_json'), str):
            try:
                hourly = json.loads(pred['hourly_json'])
            except Exception:
                hourly = {}
        elif isinstance(pred.get('hourly'), dict):
            hourly = pred['hourly']

        # Generate hourly interpolation if missing/empty
        current_aqi = pred.get('current_aqi', 0) or 0
        predicted_6h = pred.get('predicted_aqi_6h') or pred.get('fusion_value', 0) or 0

        if not hourly:
            for hour in range(1, 7):
                weight = hour / 6.0
                interpolated_aqi = current_aqi + (predicted_6h - current_aqi) * weight
                hourly[f'+{hour}h'] = {
                    'aqi': round(interpolated_aqi, 1),
                    'category': get_aqi_category(interpolated_aqi)
                }

        response = {
            'predicted_6h':  predicted_6h,
            'current_aqi':   current_aqi,
            'category':      pred.get('category', 'Unknown'),
            'confidence':    pred.get('confidence', 0),
            'models': {
                'lstm':      pred.get('lstm_value', 0),
                'arima':     pred.get('arima_value', 0),
                'expsmooth': pred.get('expsmooth_value', 0),
                'movavg':    pred.get('movavg_value', 0),
            },
            'fusion_value':  pred.get('fusion_value', 0),
            'hourly':        hourly,
            'timestamp':     pred.get('timestamp', datetime.now().isoformat()),
        }

        return jsonify(response), 200

    except Exception as e:
        return jsonify({"error": str(e)}), 500


def get_aqi_category(aqi):
    """Get AQI category string from numeric value"""
    if aqi <= 60:  return "Good"
    if aqi <= 100: return "Moderate"
    if aqi <= 150: return "Unhealthy for Sensitive Groups"
    if aqi <= 200: return "Unhealthy"
    if aqi <= 300: return "Very Unhealthy"
    return "Hazardous"


# ── ENDPOINT 3: GET /api/alerts ───────────────────────────────────────

@app.route('/api/alerts', methods=['GET'])
def get_alerts():
    """Recent air quality alerts"""
    try:
        conn = db.get_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM alerts
            ORDER BY timestamp DESC
            LIMIT 20
        ''')
        rows = cursor.fetchall()
        conn.close()

        alerts_list = []
        for row in rows:
            alerts_list.append({
                'id':         row['id'],
                'type':       row['alert_type'],
                'aqi':        row['aqi_value'],
                'message':    row['message'],
                'timestamp':  row['timestamp'],
                'email_sent': bool(row['email_sent']),
            })

        # Check if active alert
        latest = mqtt.get_latest() or db.get_latest_reading()
        active_alert = False
        current_category = "Good"

        if latest:
            nowcast = engine.run_nowcast(latest)
            if nowcast:
                current_category = nowcast['category']
                if nowcast['aqi'] >= 150:
                    active_alert = True

        return jsonify({
            'alerts':           alerts_list,
            'count':            len(alerts_list),
            'active_alert':     active_alert,
            'current_category': current_category,
            'timestamp':        datetime.now().isoformat(),
        }), 200

    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ── ENDPOINT 4: GET /api/status ───────────────────────────────────────

@app.route('/api/status', methods=['GET'])
def get_status():
    """System status check"""
    try:
        return jsonify({
            'system':         'online',
            'mqtt_connected': mqtt.connected,
            'sensors':        'active' if mqtt.get_latest() else 'no_data',
            'predictions':    'active' if scheduler.latest_results else 'initializing',
            'mqtt_cache': {
                'current': mqtt.get_cache_progress()[0],
                'max':     mqtt.get_cache_progress()[1],
                'percent': mqtt.get_cache_progress()[2],
            },
            'total_readings': db.get_reading_count(),
            'endpoints': [
                'GET /api/sensors/current',
                'GET /api/predictions',
                'GET /api/alerts',
                'GET /api/status',
                'GET /api/health',
                'GET /api/history?hours=24',
                'GET /api/predictions/history?hours=24',
                'GET /api/stats?hours=24',
                'GET /api/nowcast',
            ],
            'websocket_events': [
                'sensor_update   - Real-time sensor data (every 10s)',
                'prediction_update - New predictions (every 5-10min)',
            ],
            'timestamp': datetime.now().isoformat(),
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ── EXTRA ENDPOINTS ───────────────────────────────────────────────────

@app.route('/api/health', methods=['GET'])
def api_health():
    return get_status()

@app.route('/api/history', methods=['GET'])
def api_history():
    hours = int(request.args.get('hours', 24))
    limit = request.args.get('limit')
    readings = db.get_recent_readings(hours=hours,
                                      limit=int(limit) if limit else None)
    return jsonify({
        'readings': readings, 'count': len(readings),
        'hours': hours, 'timestamp': datetime.now().isoformat()
    })

@app.route('/api/predictions/history', methods=['GET'])
def api_prediction_history():
    hours = int(request.args.get('hours', 24))
    history = db.get_prediction_history(hours=hours)
    return jsonify({
        'predictions': history, 'count': len(history),
        'hours': hours, 'timestamp': datetime.now().isoformat()
    })

@app.route('/api/stats', methods=['GET'])
def api_stats():
    hours = int(request.args.get('hours', 24))
    stats = db.get_sensor_stats(hours=hours)
    return jsonify({
        'stats': stats, 'hours': hours,
        'timestamp': datetime.now().isoformat()
    })

@app.route('/api/nowcast', methods=['GET'])
def api_nowcast():
    latest = mqtt.get_latest() or db.get_latest_reading()
    if not latest:
        return jsonify({'error': 'No data yet'}), 404
    return jsonify(engine.run_nowcast(latest))


# ═════════════════════════════════════════════════════════════════════════
#  MAIN  -  LIVE DIGITAL TWIN SERVER
# ═════════════════════════════════════════════════════════════════════════

# Create scheduler (needs to be module-level for API access)
scheduler = PredictionScheduler(
    interval_minutes=10,
    on_prediction_done=broadcast_prediction_update,
    engine=engine
)


def main():
    print("=" * 70)
    print("  DIGITAL TWIN BACKEND - STARTING (LIVE)")
    print("=" * 70)
    print(f"   Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print()

    # ── Wire MQTT callbacks ───────────────────────────────────────────
    #  Every new reading -> broadcast via WebSocket
    def on_reading(data):
        broadcast_sensor_update(data)

    #  Cache full (30 readings / 5 min) -> trigger prediction + alerts
    def on_cache_full(cache):
        scheduler.trigger_from_cache(cache)

    mqtt.on_new_reading(on_reading)
    mqtt.on_cache_full(on_cache_full)

    # ── Thread 1: MQTT listener ──────────────────────────────────────
    print("  Starting MQTT listener...")
    mqtt_thread = threading.Thread(target=mqtt.start_non_blocking, daemon=True)
    mqtt_thread.start()
    time.sleep(2)

    if mqtt.connected:
        print("  MQTT connected and listening")
    else:
        print("  MQTT connection issue - continuing anyway")
    print()

    # ── Thread 2: Prediction scheduler ───────────────────────────────
    print("  Starting prediction scheduler...")
    scheduler_thread = threading.Thread(target=scheduler.start, daemon=True)
    scheduler_thread.start()
    print()

    # ── Thread 3: Flask + SocketIO server ────────────────────────────
    print("=" * 70)
    print("  FLASK + WEBSOCKET SERVER STARTING")
    print("=" * 70)
    print()
    print(f"  Static folder: {app.static_folder}")
    glb_path = os.path.join(app.static_folder, 'models', 'lab_room.glb')
    print(f"  GLB model:     {glb_path}")
    print(f"  GLB exists:    {os.path.isfile(glb_path)}")
    print()
    print("  API Endpoints:")
    print("    GET http://localhost:5000/api/sensors/current")
    print("    GET http://localhost:5000/api/predictions")
    print("    GET http://localhost:5000/api/alerts")
    print("    GET http://localhost:5000/api/status")
    print()
    print("  WebSocket Events:")
    print("    sensor_update      - Real-time sensor data (every 10s)")
    print("    prediction_update  - New predictions (every 5-10min)")
    print()
    print("  Dashboard:")
    print("    http://localhost:5000/")
    print()
    print("  Alert Emails:")
    print("    Sent to parents when AQI >= 150 for 5+ minutes")
    print()
    print("  Press Ctrl+C to stop")
    print("=" * 70)
    print()

    # Start Flask + SocketIO server (blocking)
    try:
        socketio.run(app, host='0.0.0.0', port=5000,
                     debug=False, use_reloader=False,
                     allow_unsafe_werkzeug=True)
    except KeyboardInterrupt:
        print("\n  Stopped by user")
        mqtt.stop()
        scheduler.stop()
        print("  Shutdown complete")


if __name__ == "__main__":
    main()