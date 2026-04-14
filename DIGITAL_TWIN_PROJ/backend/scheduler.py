"""
═══════════════════════════════════════════════════════════════════════════
SCHEDULER - Runs predictions every N minutes + alert checking
═══════════════════════════════════════════════════════════════════════════

  - Accepts callback for WebSocket broadcasting
  - Triggers AlertManager when AQI exceeds threshold
  - Cache-triggered (from MQTT) + time-scheduled fallback

Author: Stuteelekha Patnaik
Date: April 2026
═══════════════════════════════════════════════════════════════════════════
"""

import schedule
import time
import threading
from datetime import datetime
from prediction_engine import PredictionEngine
from alert_manager import AlertManager
from database import Database


class PredictionScheduler:
    """
    Runs predictions every N minutes.
    Accepts callback for WebSocket broadcasting.
    Checks alerts after every prediction.
    """

    def __init__(self, interval_minutes=10, on_prediction_done=None, engine=None):
        """
        Args:
            interval_minutes: How often to run predictions
            on_prediction_done: Callback function(results) to broadcast via WebSocket
            engine: Shared PredictionEngine (created if None)
        """
        self.interval = interval_minutes
        self.engine = engine if engine else PredictionEngine()
        self.running = False
        self.on_prediction_done = on_prediction_done
        self.latest_results = None
        self._lock = threading.Lock()

        # Alert manager for email notifications
        self.alert_mgr = AlertManager(threshold=150)

        # Database for cleanup job
        self.db = Database()

    def run_prediction_job(self, cache_data=None):
        """
        Job that runs on schedule or when cache is full.

        Args:
            cache_data: list of sensor dicts from MQTT cache (optional)
        """
        if not self._lock.acquire(blocking=False):
            print("  Prediction already running - skipping")
            return

        try:
            ts = datetime.now().strftime("%H:%M:%S")
            print(f"\n  [{ts}] Prediction triggered")

            # Run forecast (uses cache_data if provided, else DB)
            results = self.engine.run_forecast(cache_data=cache_data)

            if results:
                self.latest_results = results
                fusion_aqi = results['predictions_6h']['fusion']
                current_aqi = results['nowcast']['aqi'] if results.get('nowcast') else 0
                category = results['predictions_6h']['category']

                print(f"\n  Prediction complete: AQI {fusion_aqi:.1f} ({category})")

                # Broadcast via WebSocket
                if self.on_prediction_done:
                    try:
                        self.on_prediction_done(results)
                    except Exception as e:
                        print(f"  WebSocket broadcast error: {e}")

                # Check for alerts + email parents
                self.alert_mgr.check_and_alert(
                    current_aqi=current_aqi,
                    predicted_aqi=fusion_aqi
                )

            else:
                print("  Prediction failed - will retry next cycle")

        except Exception as e:
            print(f"  Error in prediction job: {e}")
            import traceback
            traceback.print_exc()
        finally:
            self._lock.release()

    def trigger_from_cache(self, cache_data):
        """
        Called by MQTTHandler.on_cache_full() after 30 readings (5 min).
        Runs in a separate thread so MQTT loop isn't blocked.

        Args:
            cache_data: list of sensor dicts from MQTT in-memory cache
        """
        print(f"\n  Cache-triggered prediction ({len(cache_data)} readings)")
        self.run_prediction_job(cache_data=cache_data)

    def run_cleanup_job(self):
        """Daily cleanup job — delete sensor data older than 7 days"""
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"\n  [{ts}] Daily DB cleanup triggered")
        try:
            self.db.cleanup_old_data(days_to_keep=7)
        except Exception as e:
            print(f"  Cleanup error: {e}")

    def start(self):
        """Start the scheduler (blocking - run in a thread)"""
        print("=" * 60)
        print("PREDICTION SCHEDULER STARTING")
        print("=" * 60)
        print(f"  Interval: Every {self.interval} minutes")
        print(f"  Alert threshold: AQI >= {self.alert_mgr.threshold}")
        print(f"  Email alerts: {'Enabled' if self.alert_mgr.email_enabled else 'Disabled'}")
        print(f"  DB cleanup: Sensor data older than 7 days auto-deleted")
        print(f"  Started at: {datetime.now()}")
        print()

        # Schedule prediction job
        schedule.every(self.interval).minutes.do(self.run_prediction_job)

        # Schedule daily cleanup at midnight
        schedule.every().day.at("00:00").do(self.run_cleanup_job)

        # Run cleanup once at startup to trim any leftover old data
        threading.Thread(target=self.run_cleanup_job, daemon=True).start()

        # Run prediction once immediately
        print("  Running initial prediction...")
        threading.Thread(target=self.run_prediction_job, daemon=True).start()

        # Start loop
        self.running = True
        print(f"\n  Scheduler active - predictions every {self.interval} min")
        print(f"  DB cleanup scheduled daily at 00:00")

        try:
            while self.running:
                schedule.run_pending()
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n  Scheduler stopped by user")
            self.stop()

    def stop(self):
        """Stop the scheduler"""
        self.running = False
        schedule.clear()
        print("  Scheduler stopped")


if __name__ == "__main__":
    scheduler = PredictionScheduler(interval_minutes=10)
    scheduler.start()