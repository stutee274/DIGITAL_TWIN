
"""
═══════════════════════════════════════════════════════════════════════════
DATABASE MODULE - Updated for ESP32 Multi-Gas Format
═══════════════════════════════════════════════════════════════════════════

Matches ESP32 JSON:
  readings.pm2_5, readings.pm10
  readings.co_ugm3, readings.no2_ugm3, readings.so2_ugm3, readings.o3_ugm3
  readings.temperature, readings.humidity
  readings.pressure_msl_hpa, readings.cloud_cover_percent
  readings.dust_ugm3

Author: Stuteelekha Patnaik
Date: April 2026
═══════════════════════════════════════════════════════════════════════════
"""

import sqlite3
import json
from datetime import datetime, timedelta
from pathlib import Path


class Database:
    def __init__(self, db_path='data/sensor_data.db'):
        """Initialize database connection"""
        self.db_path = db_path

        # Create data directory if doesn't exist
        Path('data').mkdir(exist_ok=True)

        # Create / migrate tables
        self.create_tables()
        self.migrate_tables()

    def get_connection(self):
        """Get database connection"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row          # access columns by name
        return conn

    # ─────────────────────────────────────────────────────────────────────
    # TABLE CREATION & MIGRATION
    # ─────────────────────────────────────────────────────────────────────

    def create_tables(self):
        """Create all necessary tables"""
        conn = sqlite3.connect(self.db_path)     # plain conn for DDL
        cursor = conn.cursor()

        # Table 1: Sensor readings  — NEW schema with individual gases
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS sensor_readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                sensor_name TEXT NOT NULL,
                pm25 REAL,
                pm10 REAL,
                co_ugm3 REAL DEFAULT 0,
                no2_ugm3 REAL DEFAULT 0,
                so2_ugm3 REAL DEFAULT 0,
                o3_ugm3 REAL DEFAULT 0,
                temperature REAL,
                humidity REAL,
                pressure REAL DEFAULT 1013.25,
                cloud_cover REAL DEFAULT 50,
                dust_ugm3 REAL DEFAULT 0,
                raw_data TEXT
            )
        ''')

        # Table 2: Predictions
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS predictions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                prediction_type TEXT DEFAULT 'forecast',
                current_aqi REAL,
                predicted_aqi_6h REAL,
                lstm_value REAL,
                arima_value REAL,
                expsmooth_value REAL,
                movavg_value REAL,
                fusion_value REAL,
                confidence REAL,
                category TEXT,
                hourly_json TEXT
            )
        ''')

        # Table 3: Alerts
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                alert_type TEXT,
                aqi_value REAL,
                message TEXT,
                email_sent BOOLEAN DEFAULT 0,
                sent_at DATETIME
            )
        ''')

        conn.commit()
        conn.close()
        print("[OK] Database tables ready")

    def migrate_tables(self):
        """Add new columns to existing tables (safe — ignores if exists)"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        new_cols = [
            ("sensor_readings", "co_ugm3",      "REAL DEFAULT 0"),
            ("sensor_readings", "no2_ugm3",     "REAL DEFAULT 0"),
            ("sensor_readings", "so2_ugm3",     "REAL DEFAULT 0"),
            ("sensor_readings", "o3_ugm3",      "REAL DEFAULT 0"),
            ("sensor_readings", "pressure",     "REAL DEFAULT 1013.25"),
            ("sensor_readings", "cloud_cover",  "REAL DEFAULT 50"),
            ("sensor_readings", "dust_ugm3",    "REAL DEFAULT 0"),
            ("predictions",     "prediction_type", "TEXT DEFAULT 'forecast'"),
            ("predictions",     "hourly_json",  "TEXT"),
        ]

        for table, col, col_type in new_cols:
            try:
                cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")
            except sqlite3.OperationalError:
                pass        # column already exists

        conn.commit()
        conn.close()

    # ─────────────────────────────────────────────────────────────────────
    # INSERT METHODS
    # ─────────────────────────────────────────────────────────────────────

    def insert_sensor_reading(self, sensor_name, data):
        """
        Insert a new sensor reading (matches ESP32 multi-gas format)

        Expected data dict keys:
            pm25, pm10, co_ugm3, no2_ugm3, so2_ugm3, o3_ugm3,
            temperature, humidity, pressure, cloud_cover, dust_ugm3
        """
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
            INSERT INTO sensor_readings
            (sensor_name, pm25, pm10,
             co_ugm3, no2_ugm3, so2_ugm3, o3_ugm3,
             temperature, humidity,
             pressure, cloud_cover, dust_ugm3,
             raw_data)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            sensor_name,
            data.get('pm25', 0),
            data.get('pm10', 0),
            data.get('co_ugm3', 0),
            data.get('no2_ugm3', 0),
            data.get('so2_ugm3', 0),
            data.get('o3_ugm3', 0),
            data.get('temperature', 0),
            data.get('humidity', 0),
            data.get('pressure', 1013.25),
            data.get('cloud_cover', 50),
            data.get('dust_ugm3', 0),
            json.dumps(data)
        ))

        conn.commit()
        conn.close()

    def insert_prediction(self, prediction_data):
        """Insert a new prediction result"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
            INSERT INTO predictions
            (prediction_type, current_aqi, predicted_aqi_6h,
             lstm_value, arima_value, expsmooth_value, movavg_value,
             fusion_value, confidence, category, hourly_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            prediction_data.get('prediction_type', 'forecast'),
            prediction_data.get('current_aqi'),
            prediction_data.get('predicted_aqi_6h'),
            prediction_data.get('lstm_value'),
            prediction_data.get('arima_value'),
            prediction_data.get('expsmooth_value'),
            prediction_data.get('movavg_value'),
            prediction_data.get('fusion_value'),
            prediction_data.get('confidence'),
            prediction_data.get('category'),
            json.dumps(prediction_data.get('hourly', {}))
        ))

        conn.commit()
        conn.close()
        print(f"  [OK] Saved prediction: AQI {prediction_data.get('predicted_aqi_6h')}")

    def insert_alert(self, alert_type, aqi_value, message, email_sent=False):
        """Insert a new alert"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        sent_at = datetime.now().isoformat() if email_sent else None

        cursor.execute('''
            INSERT INTO alerts
            (alert_type, aqi_value, message, email_sent, sent_at)
            VALUES (?, ?, ?, ?, ?)
        ''', (alert_type, aqi_value, message, email_sent, sent_at))

        conn.commit()
        conn.close()
        print(f"  [OK] Alert logged: {message}")

    # ─────────────────────────────────────────────────────────────────────
    # QUERY METHODS
    # ─────────────────────────────────────────────────────────────────────

    def get_recent_readings(self, hours=24, limit=None):
        """Get recent sensor readings as list of dicts"""
        conn = self.get_connection()
        cursor = conn.cursor()

        query = '''
            SELECT * FROM sensor_readings
            WHERE timestamp > datetime('now', '-' || ? || ' hours')
            ORDER BY timestamp ASC
        '''

        if limit:
            query += f' LIMIT {limit}'

        cursor.execute(query, (hours,))
        rows = cursor.fetchall()
        conn.close()

        # Convert Row objects to dicts
        return [dict(row) for row in rows]

    def get_readings_since(self, minutes=5):
        """Get readings from the last N minutes (for cache window)"""
        conn = self.get_connection()
        cursor = conn.cursor()

        cursor.execute('''
            SELECT * FROM sensor_readings
            WHERE timestamp > datetime('now', '-' || ? || ' minutes')
            ORDER BY timestamp ASC
        ''', (minutes,))

        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    def get_latest_reading(self):
        """Get the most recent sensor reading"""
        conn = self.get_connection()
        cursor = conn.cursor()

        cursor.execute('''
            SELECT * FROM sensor_readings
            ORDER BY timestamp DESC
            LIMIT 1
        ''')

        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    def get_latest_prediction(self):
        """Get the most recent prediction"""
        conn = self.get_connection()
        cursor = conn.cursor()

        cursor.execute('''
            SELECT * FROM predictions
            ORDER BY timestamp DESC
            LIMIT 1
        ''')

        row = cursor.fetchone()
        conn.close()

        if row:
            result = dict(row)
            # Parse hourly_json back to dict
            if result.get('hourly_json'):
                try:
                    result['hourly'] = json.loads(result['hourly_json'])
                except Exception:
                    result['hourly'] = {}
            return result
        return None

    def get_prediction_history(self, hours=24):
        """Get prediction history for charts"""
        conn = self.get_connection()
        cursor = conn.cursor()

        cursor.execute('''
            SELECT * FROM predictions
            WHERE timestamp > datetime('now', '-' || ? || ' hours')
            ORDER BY timestamp ASC
        ''', (hours,))

        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    def get_sensor_stats(self, hours=24):
        """Get aggregated sensor statistics"""
        conn = self.get_connection()
        cursor = conn.cursor()

        cursor.execute('''
            SELECT
                COUNT(*) as total_readings,
                MIN(pm25) as pm25_min,   MAX(pm25) as pm25_max,   AVG(pm25) as pm25_avg,
                MIN(pm10) as pm10_min,   MAX(pm10) as pm10_max,   AVG(pm10) as pm10_avg,
                MIN(co_ugm3) as co_min,  MAX(co_ugm3) as co_max,  AVG(co_ugm3) as co_avg,
                MIN(no2_ugm3) as no2_min, MAX(no2_ugm3) as no2_max, AVG(no2_ugm3) as no2_avg,
                MIN(so2_ugm3) as so2_min, MAX(so2_ugm3) as so2_max, AVG(so2_ugm3) as so2_avg,
                MIN(o3_ugm3) as o3_min,  MAX(o3_ugm3) as o3_max,  AVG(o3_ugm3) as o3_avg,
                MIN(temperature) as temp_min, MAX(temperature) as temp_max, AVG(temperature) as temp_avg,
                MIN(humidity) as hum_min, MAX(humidity) as hum_max, AVG(humidity) as hum_avg
            FROM sensor_readings
            WHERE timestamp > datetime('now', '-' || ? || ' hours')
        ''', (hours,))

        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else {}

    def get_last_alert(self):
        """Get the most recent alert"""
        conn = self.get_connection()
        cursor = conn.cursor()

        cursor.execute('''
            SELECT * FROM alerts
            ORDER BY timestamp DESC
            LIMIT 1
        ''')

        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    def get_reading_count(self):
        """Get total reading count"""
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT COUNT(*) as cnt FROM sensor_readings')
        row = cursor.fetchone()
        conn.close()
        return row['cnt'] if row else 0

    def cleanup_old_data(self, days_to_keep=7):
        """
        Delete sensor readings older than X days to save space
        
        Args:
            days_to_keep: How many days of history to keep (default 7)
        """
        conn = self.get_connection()
        cursor = conn.cursor()
        
        # Delete old sensor readings
        cursor.execute('''
            DELETE FROM sensor_readings 
            WHERE timestamp < datetime('now', '-' || ? || ' days')
        ''', (days_to_keep,))
        
        deleted_readings = cursor.rowcount
        
        # Delete old predictions (keep 30 days)
        cursor.execute('''
            DELETE FROM predictions 
            WHERE timestamp < datetime('now', '-30 days')
        ''')
        
        deleted_predictions = cursor.rowcount
        
        # Delete old alerts (keep 30 days)
        cursor.execute('''
            DELETE FROM alerts 
            WHERE timestamp < datetime('now', '-30 days')
        ''')
        
        deleted_alerts = cursor.rowcount
        
        conn.commit()
        conn.close()
        
        print(f"  [CLEANUP] Deleted {deleted_readings} old readings, "
              f"{deleted_predictions} predictions, {deleted_alerts} alerts")
        
        # Vacuum database to reclaim space
        conn = sqlite3.connect(self.db_path)
        conn.execute('VACUUM')
        conn.close()
        
        print("  [OK] Database optimized - space reclaimed")


# ═══════════════════════════════════════════════════════════════════════════
# TEST
# ═══════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("=" * 50)
    print("DATABASE TEST - ESP32 Multi-Gas Format")
    print("=" * 50)

    db = Database()

    # Test insert with new format
    test_data = {
        'pm25': 83.8,
        'pm10': 178.9,
        'co_ugm3': 52.7,
        'no2_ugm3': 36.1,
        'so2_ugm3': 20.1,
        'o3_ugm3': 7.5,
        'temperature': 32.3,
        'humidity': 60.0,
        'pressure': 1013.25,
        'cloud_cover': 50.0,
        'dust_ugm3': 83.8
    }

    db.insert_sensor_reading('ESP32_School_Monitor', test_data)
    print("[OK] Insert OK")

    # Test retrieve
    latest = db.get_latest_reading()
    if latest:
        print(f"  PM2.5={latest['pm25']}, CO={latest['co_ugm3']}, "
              f"NO2={latest['no2_ugm3']}, Temp={latest['temperature']}°C")

    stats = db.get_sensor_stats(hours=1)
    print(f"  Stats: {stats.get('total_readings', 0)} readings in last hour")

    print("\n[OK] Database setup complete!")