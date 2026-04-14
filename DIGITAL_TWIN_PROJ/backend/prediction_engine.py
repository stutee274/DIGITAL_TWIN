
"""
═══════════════════════════════════════════════════════════════════════════
PREDICTION ENGINE - Updated for ESP32 Multi-Gas + Nowcast/Forecast
═══════════════════════════════════════════════════════════════════════════

Two prediction modes:
  NOWCAST  — instant AQI from current sensor readings (multi-pollutant)
  FORECAST — LSTM + ARIMA + ExpSmooth + MovAvg fusion after 5-min cache

ESP32 now sends real co_ugm3, no2_ugm3, so2_ugm3, o3_ugm3
→ no more zeros / proxies in the 30-feature LSTM input

Author: Stuteelekha Patnaik
Date: April 2026
═══════════════════════════════════════════════════════════════════════════
"""

import math
import numpy as np
import pandas as pd
from datetime import datetime, timedelta
try:
    from tensorflow import keras
    TF_AVAILABLE = True
except ImportError:
    TF_AVAILABLE = False
    keras = None
    print("  [!] TensorFlow not available -- LSTM disabled, using statistical models only")
import pickle
from database import Database
from fusion_algorithm import FusionAlgorithms


class PredictionEngine:
    """
    Complete prediction engine:
    - Loads your trained LSTM model
    - Runs ARIMA, ExpSmooth, MovAvg
    - Fuses predictions with weights
    - Generates nowcast + hourly forecasts
    """

    def __init__(self):
        import os
        base_dir = os.path.dirname(os.path.abspath(__file__))
        model_path = os.path.join(base_dir, 'models', 'aqi_lstm_final.keras')
        scaler_path = os.path.join(base_dir, 'models', 'scaler_X.pkl')
        self.db = Database()
        self.fusion = FusionAlgorithms()

        # ── Load LSTM model ───────────────────────────────────────────
        if TF_AVAILABLE:
            print("  Loading LSTM model...")
            try:
                self.lstm_model = keras.models.load_model(model_path)
                print("  LSTM model loaded OK")
            except Exception as e:
                print(f"  LSTM model failed: {e}")
                self.lstm_model = None
        else:
            self.lstm_model = None

        # ── Load scaler ───────────────────────────────────────────────
        print("  📦 Loading scaler...")
        try:
            with open(scaler_path, 'rb') as f:
                self.scaler = pickle.load(f)
            print("  ✅ Scaler loaded")
        except Exception as e:
            print(f"  ⚠️  Scaler failed: {e}")
            self.scaler = None

        # ── Fusion weights ────────────────────────────────────────────
        self.weights = {
            'lstm':      0.70,
            'arima':     0.15,
            'expsmooth': 0.10,
            'movavg':    0.05
        }

        # ── Latest results (accessible by API) ───────────────────────
        self.latest_nowcast = None
        self.latest_forecast = None

        print(f"  🧮 Fusion weights: {self.weights}")

    # ══════════════════════════════════════════════════════════════════
    #  NOWCAST  — instant AQI from latest reading
    # ══════════════════════════════════════════════════════════════════

    def run_nowcast(self, sensor_data=None):
        """
        Compute current AQI from a single reading using multi-pollutant
        sub-index method (Indian NAQI / US EPA style).

        Args:
            sensor_data: dict with pm25, pm10, co_ugm3, no2_ugm3, etc.
                         If None, fetches latest from DB.

        Returns:
            dict with aqi, dominant_pollutant, category, sub_indices, raw
        """
        if sensor_data is None:
            sensor_data = self.db.get_latest_reading()
            if not sensor_data:
                print("  ⚠️  No data for nowcast")
                return None

        pm25 = float(sensor_data.get('pm25', 0))
        pm10 = float(sensor_data.get('pm10', 0))
        co   = float(sensor_data.get('co_ugm3', 0))
        no2  = float(sensor_data.get('no2_ugm3', 0))
        so2  = float(sensor_data.get('so2_ugm3', 0))
        o3   = float(sensor_data.get('o3_ugm3', 0))

        # Sub-indices (AQI per pollutant)
        sub = {
            'PM2.5': self.fusion.calculate_aqi_from_pm25(pm25),
            'PM10':  self._aqi_from_pm10(pm10),
            'CO':    self._aqi_from_co(co),
            'NO2':   self._aqi_from_no2(no2),
            'SO2':   self._aqi_from_so2(so2),
            'O3':    self._aqi_from_o3(o3),
        }

        overall_aqi = max(sub.values())
        dominant = max(sub, key=sub.get)
        category = self.get_aqi_category(overall_aqi)

        result = {
            'aqi':                round(overall_aqi, 1),
            'dominant_pollutant': dominant,
            'category':           category,
            'sub_indices':        {k: round(v, 1) for k, v in sub.items()},
            'raw': {
                'pm25': pm25, 'pm10': pm10,
                'co_ugm3': co, 'no2_ugm3': no2,
                'so2_ugm3': so2, 'o3_ugm3': o3,
                'temperature': float(sensor_data.get('temperature', 0)),
                'humidity':    float(sensor_data.get('humidity', 0)),
            },
            'timestamp': datetime.now().isoformat(),
        }

        self.latest_nowcast = result
        return result

    # ══════════════════════════════════════════════════════════════════
    #  FORECAST  — full LSTM + fusion pipeline
    # ══════════════════════════════════════════════════════════════════

    def run_forecast(self, cache_data=None):
        """
        Full prediction pipeline after 5-min cache is ready.

        Args:
            cache_data: list of sensor dicts (from MQTT cache) – optional.
                        Falls back to DB if None.

        Returns:
            dict with nowcast, predictions_6h, hourly
        """
        print("\n" + "=" * 60)
        print("🔮 RUNNING FORECAST PIPELINE")
        print("=" * 60)

        # ── Step 1: get data ──────────────────────────────────────────
        if cache_data and len(cache_data) > 0:
            df = pd.DataFrame(cache_data)
            df['timestamp'] = pd.to_datetime(df['timestamp'])
            print(f"  📊 Using cache: {len(df)} readings")
        else:
            df = self.fetch_recent_data(hours=24)

        if df is None or len(df) == 0:
            print("  ❌ No data for forecast")
            return None

        # ── Nowcast from latest row ───────────────────────────────────
        last_row = df.iloc[-1].to_dict()
        nowcast = self.run_nowcast(last_row)
        current_aqi = nowcast['aqi'] if nowcast else 0
        print(f"\n  📊 NOWCAST: AQI = {current_aqi:.1f}")

        # ── Step 2: LSTM ──────────────────────────────────────────────
        print("\n  🧠 Running LSTM...")
        X_lstm = self.preprocess_for_lstm(df)
        lstm_aqi = self.predict_lstm(X_lstm) if X_lstm is not None else None

        if lstm_aqi:
            print(f"     ✅ LSTM: AQI {lstm_aqi:.1f}")
        else:
            lstm_aqi = current_aqi
            print(f"     ⚠️  LSTM fallback: {current_aqi:.1f}")

        # ── Step 3: ARIMA ─────────────────────────────────────────────
        print("\n  📈 Running ARIMA...")
        pm25_series = df['pm25'].values.astype(float)
        arima_aqi = self.fusion.predict_arima(pm25_series, steps=36)
        print(f"     ✅ ARIMA: AQI {arima_aqi:.1f}")

        # ── Step 4: Exponential Smoothing ─────────────────────────────
        print("\n  🔄 Running ExpSmooth...")
        exp_aqi = self.fusion.predict_exponential_smoothing(pm25_series, steps=36)
        print(f"     ✅ ExpSmooth: AQI {exp_aqi:.1f}")

        # ── Step 5: Moving Average ────────────────────────────────────
        print("\n  📊 Running MovAvg...")
        mavg_aqi = self.fusion.predict_moving_average(pm25_series, window=72)
        print(f"     ✅ MovAvg: AQI {mavg_aqi:.1f}")

        # ── Step 6: FUSION ────────────────────────────────────────────
        fusion_aqi = (
            lstm_aqi  * self.weights['lstm']  +
            arima_aqi * self.weights['arima'] +
            exp_aqi   * self.weights['expsmooth'] +
            mavg_aqi  * self.weights['movavg']
        )

        print(f"\n  🎯 FUSION:")
        print(f"     LSTM   (70%): {lstm_aqi:.1f} × 0.70 = {lstm_aqi*0.70:.1f}")
        print(f"     ARIMA  (15%): {arima_aqi:.1f} × 0.15 = {arima_aqi*0.15:.1f}")
        print(f"     ExpSm  (10%): {exp_aqi:.1f} × 0.10 = {exp_aqi*0.10:.1f}")
        print(f"     MovAvg  (5%): {mavg_aqi:.1f} × 0.05 = {mavg_aqi*0.05:.1f}")
        print(f"     {'─'*45}")
        print(f"     RESULT:       {fusion_aqi:.1f}")

        category = self.get_aqi_category(fusion_aqi)
        preds = [lstm_aqi, arima_aqi, exp_aqi, mavg_aqi]
        confidence = max(0, min(100, 100 - float(np.std(preds))))

        hourly = self.generate_hourly_predictions(current_aqi, fusion_aqi)

        results = {
            'timestamp': datetime.now().isoformat(),
            'nowcast': nowcast,
            'predictions_6h': {
                'lstm':       round(lstm_aqi, 1),
                'arima':      round(arima_aqi, 1),
                'expsmooth':  round(exp_aqi, 1),
                'movavg':     round(mavg_aqi, 1),
                'fusion':     round(fusion_aqi, 1),
                'category':   category,
                'confidence': round(confidence, 1),
            },
            'hourly': hourly,
        }

        # ── Save ──────────────────────────────────────────────────────
        self.save_prediction(results)
        self.latest_forecast = results

        print(f"\n  ✅ Forecast complete — AQI {fusion_aqi:.1f} ({category})")
        print("=" * 60)

        return results

    # convenience alias — old code calls this
    def run_complete_prediction(self):
        return self.run_forecast()

    # ══════════════════════════════════════════════════════════════════
    #  DATA FETCHING
    # ══════════════════════════════════════════════════════════════════

    def fetch_recent_data(self, hours=24):
        """Fetch recent sensor data from database as DataFrame"""
        readings = self.db.get_recent_readings(hours=hours)

        if not readings:
            print(f"  ⚠️  No data in last {hours}h")
            return None

        df = pd.DataFrame(readings)
        df['timestamp'] = pd.to_datetime(df['timestamp'])
        df = df.sort_values('timestamp')

        print(f"  ✅ Fetched {len(df)} readings from last {hours}h")
        return df

    # ══════════════════════════════════════════════════════════════════
    #  LSTM PREPROCESSING  — uses REAL gas values from ESP32
    # ══════════════════════════════════════════════════════════════════

    def preprocess_for_lstm(self, df):
        """
        Build the (1, 24, 30) input tensor.

        30 features in scaler order:
          pm2_5, pm10, co, no2, so2, o3, dust, humidity, dew_point,
          wind_speed, rain, pressure, cloud_cover, latitude, longitude,
          is_weekend, is_raining, heavy_rain, festival_period,
          crop_burning_season, season_enc, tod_enc, city_enc,
          hour_sin, hour_cos, month_sin, month_cos,
          pollution_trap, dew_humidity, pressure_anom
        """
        try:
            # Resample to ~10-min intervals
            df_r = df.set_index('timestamp').resample('10min').mean(numeric_only=True)
            df_r = df_r.ffill()
            df_r = df_r.tail(24)

            n_rows = len(df_r)
            now = datetime.now()

            all_rows = []
            for i in range(n_rows):
                row = df_r.iloc[i]

                pm25_val  = float(row.get('pm25', 0))
                pm10_val  = float(row.get('pm10', 0))
                # ★ REAL gas values from ESP32 (no more zeros!)
                co_val    = float(row.get('co_ugm3', 0))
                no2_val   = float(row.get('no2_ugm3', 0))
                so2_val   = float(row.get('so2_ugm3', 0))
                o3_val    = float(row.get('o3_ugm3', 0))
                dust_val  = float(row.get('dust_ugm3', pm10_val))
                humidity  = float(row.get('humidity', 50))
                temp      = float(row.get('temperature', 30))
                pressure  = float(row.get('pressure', 1013.25))
                cloud     = float(row.get('cloud_cover', 50))

                step_time = now - timedelta(minutes=(n_rows - 1 - i) * 10)
                hour = step_time.hour
                month = step_time.month

                dew_point = temp - ((100 - humidity) / 5.0)

                # Season: 0=Winter 1=Spring 2=Summer 3=Monsoon
                if month in (12, 1, 2):   season_enc = 0
                elif month in (3, 4, 5):  season_enc = 1
                elif month in (6, 7, 8):  season_enc = 2
                else:                     season_enc = 3

                # Time-of-day encoding
                if   hour < 4:  tod_enc = 0
                elif hour < 8:  tod_enc = 5
                elif hour < 12: tod_enc = 1
                elif hour < 16: tod_enc = 2
                elif hour < 20: tod_enc = 3
                else:           tod_enc = 4

                crop_burning = 1 if month in (10, 11) else 0
                festival     = 1 if month in (10, 11) else 0

                hour_sin  = math.sin(2 * math.pi * hour / 24)
                hour_cos  = math.cos(2 * math.pi * hour / 24)
                month_sin = math.sin(2 * math.pi * month / 12)
                month_cos = math.cos(2 * math.pi * month / 12)

                pollution_trap = (pm25_val * humidity) / (temp + 1)
                dew_humidity   = dew_point * humidity / 100.0
                pressure_anom  = pressure - 1013.0

                feature_row = [
                    pm25_val,        # 0  pm2_5
                    pm10_val,        # 1  pm10
                    co_val,          # 2  co       ★ REAL
                    no2_val,         # 3  no2      ★ REAL
                    so2_val,         # 4  so2      ★ REAL
                    o3_val,          # 5  o3       ★ REAL
                    dust_val,        # 6  dust     ★ REAL
                    humidity,        # 7  humidity
                    dew_point,       # 8  dew_point
                    5.0,             # 9  wind_speed (default)
                    0.0,             # 10 rain
                    pressure,        # 11 pressure ★ REAL
                    cloud,           # 12 cloud_cover ★ REAL
                    28.6,            # 13 latitude
                    77.2,            # 14 longitude
                    1.0 if step_time.weekday() >= 5 else 0.0,  # 15 is_weekend
                    0.0,             # 16 is_raining
                    0.0,             # 17 heavy_rain
                    float(festival), # 18 festival_period
                    float(crop_burning),  # 19 crop_burning_season
                    float(season_enc),    # 20 season_enc
                    float(tod_enc),       # 21 tod_enc
                    0.0,             # 22 city_enc
                    hour_sin,        # 23 hour_sin
                    hour_cos,        # 24 hour_cos
                    month_sin,       # 25 month_sin
                    month_cos,       # 26 month_cos
                    pollution_trap,  # 27 pollution_trap
                    dew_humidity,    # 28 dew_humidity
                    pressure_anom,   # 29 pressure_anom
                ]
                all_rows.append(feature_row)

            X = np.array(all_rows)

            # Pad if < 24 time steps
            if len(X) < 24:
                padding = np.zeros((24 - len(X), 30))
                X = np.vstack([padding, X])

            print(f"     ✅ Feature matrix: {X.shape} (need 24×30)")

            # Normalise
            if self.scaler:
                X_scaled = self.scaler.transform(X)
            else:
                x_min = X.min(axis=0)
                x_max = X.max(axis=0)
                X_scaled = (X - x_min) / (x_max - x_min + 1e-8)

            return X_scaled.reshape(1, 24, 30)

        except Exception as e:
            print(f"  ❌ Preprocessing failed: {e}")
            import traceback
            traceback.print_exc()
            return None

    # ══════════════════════════════════════════════════════════════════
    #  LSTM INFERENCE
    # ══════════════════════════════════════════════════════════════════

    def predict_lstm(self, X):
        """Run LSTM prediction → AQI value"""
        if self.lstm_model is None:
            return None
        try:
            prediction = self.lstm_model.predict(X, verbose=0)

            predicted_aqi = float(prediction['aqi_output'][0][0])

            cat_names = ['Good', 'Moderate', 'Unhealthy for SG',
                         'Unhealthy', 'Very Unhealthy', 'Hazardous']
            cat_probs = prediction['cat_output'][0]
            predicted_cat = cat_names[int(np.argmax(cat_probs))]
            conf = float(max(cat_probs)) * 100

            print(f"     📋 Category: {predicted_cat} ({conf:.1f}%)")
            return predicted_aqi

        except Exception as e:
            print(f"  ❌ LSTM prediction failed: {e}")
            import traceback
            traceback.print_exc()
            return None

    # ══════════════════════════════════════════════════════════════════
    #  HOURLY PREDICTIONS
    # ══════════════════════════════════════════════════════════════════

    def generate_hourly_predictions(self, current_aqi, predicted_6h_aqi):
        """Linear interpolation for +1h … +6h"""
        hourly = {}
        for h in range(1, 7):
            w = h / 6.0
            aqi = current_aqi + (predicted_6h_aqi - current_aqi) * w
            hourly[f'+{h}h'] = {
                'aqi': round(aqi, 1),
                'category': self.get_aqi_category(aqi),
            }
        return hourly

    # ══════════════════════════════════════════════════════════════════
    #  AQI CATEGORY + SUB-INDEX HELPERS
    # ══════════════════════════════════════════════════════════════════

    def get_aqi_category(self, aqi):
        if aqi <= 60:  return "Good"
        if aqi <= 100: return "Moderate"
        if aqi <= 150: return "Unhealthy for Sensitive Groups"
        if aqi <= 200: return "Unhealthy"
        if aqi <= 300: return "Very Unhealthy"
        return "Hazardous"

    # ── PM10 sub-index ────────────────────────────────────────────────
    def _aqi_from_pm10(self, pm10):
        if pm10 <= 54:    return (50/54) * pm10
        if pm10 <= 154:   return ((100-51)/(154-55)) * (pm10-55) + 51
        if pm10 <= 254:   return ((150-101)/(254-155)) * (pm10-155) + 101
        if pm10 <= 354:   return ((200-151)/(354-255)) * (pm10-255) + 151
        if pm10 <= 424:   return ((300-201)/(424-355)) * (pm10-355) + 201
        return ((500-301)/(604-425)) * (pm10-425) + 301

    # ── CO sub-index (μg/m³, 8-hr avg) ───────────────────────────────
    def _aqi_from_co(self, co_ugm3):
        # Convert μg/m³ → ppm  (CO MW=28, at 25°C, 1atm)
        co_ppm = co_ugm3 / 1145.0
        if co_ppm <= 4.4:   return (50/4.4) * co_ppm
        if co_ppm <= 9.4:   return ((100-51)/(9.4-4.5)) * (co_ppm-4.5) + 51
        if co_ppm <= 12.4:  return ((150-101)/(12.4-9.5)) * (co_ppm-9.5) + 101
        if co_ppm <= 15.4:  return ((200-151)/(15.4-12.5)) * (co_ppm-12.5) + 151
        if co_ppm <= 30.4:  return ((300-201)/(30.4-15.5)) * (co_ppm-15.5) + 201
        return ((500-301)/(50.4-30.5)) * (co_ppm-30.5) + 301

    # ── NO2 sub-index (μg/m³ → ppb) ──────────────────────────────────
    def _aqi_from_no2(self, no2_ugm3):
        no2_ppb = no2_ugm3 / 1.88
        if no2_ppb <= 53:   return (50/53) * no2_ppb
        if no2_ppb <= 100:  return ((100-51)/(100-54)) * (no2_ppb-54) + 51
        if no2_ppb <= 360:  return ((150-101)/(360-101)) * (no2_ppb-101) + 101
        if no2_ppb <= 649:  return ((200-151)/(649-361)) * (no2_ppb-361) + 151
        if no2_ppb <= 1249: return ((300-201)/(1249-650)) * (no2_ppb-650) + 201
        return ((500-301)/(2049-1250)) * (no2_ppb-1250) + 301

    # ── SO2 sub-index (μg/m³ → ppb) ──────────────────────────────────
    def _aqi_from_so2(self, so2_ugm3):
        so2_ppb = so2_ugm3 / 2.62
        if so2_ppb <= 35:   return (50/35) * so2_ppb
        if so2_ppb <= 75:   return ((100-51)/(75-36)) * (so2_ppb-36) + 51
        if so2_ppb <= 185:  return ((150-101)/(185-76)) * (so2_ppb-76) + 101
        if so2_ppb <= 304:  return ((200-151)/(304-186)) * (so2_ppb-186) + 151
        return ((300-201)/(604-305)) * (so2_ppb-305) + 201

    # ── O3 sub-index (μg/m³ → ppb) ───────────────────────────────────
    def _aqi_from_o3(self, o3_ugm3):
        o3_ppb = o3_ugm3 / 1.96
        if o3_ppb <= 54:    return (50/54) * o3_ppb
        if o3_ppb <= 70:    return ((100-51)/(70-55)) * (o3_ppb-55) + 51
        if o3_ppb <= 85:    return ((150-101)/(85-71)) * (o3_ppb-71) + 101
        if o3_ppb <= 105:   return ((200-151)/(105-86)) * (o3_ppb-86) + 151
        if o3_ppb <= 200:   return ((300-201)/(200-106)) * (o3_ppb-106) + 201
        return ((500-301)/(504-201)) * (o3_ppb-201) + 301

    # ══════════════════════════════════════════════════════════════════
    #  SAVE TO DB
    # ══════════════════════════════════════════════════════════════════

    def save_prediction(self, results):
        prediction_data = {
            'prediction_type': 'forecast',
            'current_aqi':      results['nowcast']['aqi'] if results.get('nowcast') else 0,
            'predicted_aqi_6h': results['predictions_6h']['fusion'],
            'lstm_value':       results['predictions_6h']['lstm'],
            'arima_value':      results['predictions_6h']['arima'],
            'expsmooth_value':  results['predictions_6h']['expsmooth'],
            'movavg_value':     results['predictions_6h']['movavg'],
            'fusion_value':     results['predictions_6h']['fusion'],
            'confidence':       results['predictions_6h']['confidence'],
            'category':         results['predictions_6h']['category'],
            'hourly':           results.get('hourly', {}),
        }
        self.db.insert_prediction(prediction_data)


# ═══════════════════════════════════════════════════════════════════════════
# STANDALONE TEST
# ═══════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import sys, io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    
    print("=" * 60)
    print("PREDICTION ENGINE TEST — ESP32 Multi-Gas")
    print("=" * 60)

    engine = PredictionEngine()

    # Test nowcast with sample ESP32 data
    sample = {
        'pm25': 83.8, 'pm10': 178.9,
        'co_ugm3': 52.7, 'no2_ugm3': 36.1,
        'so2_ugm3': 20.1, 'o3_ugm3': 7.5,
        'temperature': 32.3, 'humidity': 60.0,
    }

    print("\n--- NOWCAST TEST ---")
    nc = engine.run_nowcast(sample)
    if nc:
        print(f"  AQI: {nc['aqi']}  Category: {nc['category']}")
        print(f"  Dominant: {nc['dominant_pollutant']}")
        print(f"  Sub-indices: {nc['sub_indices']}")

    print("\n--- FORECAST TEST ---")
    results = engine.run_forecast()
    if results:
        print(f"  Nowcast:  AQI {results['nowcast']['aqi']}")
        print(f"  Forecast: AQI {results['predictions_6h']['fusion']}")
        print(f"  Category: {results['predictions_6h']['category']}")