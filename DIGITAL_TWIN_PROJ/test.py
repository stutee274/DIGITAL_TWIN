from backend.alert_manager import AlertManager
from datetime import datetime, timedelta

print("="*50)
print("EMAIL ALERT DEMONSTRATION")
print("="*50)

# Configure for demo (lower threshold)
alert = AlertManager(
    threshold=60,  # Lower for demo
    email_enabled=True,
    persistence_minutes=1
)

print("\n1. Simulating high AQI...")
alert.check_and_alert(current_aqi=165)

print("\n2. Skipping 1-minute wait...")
alert.alert_start_time = datetime.now() - timedelta(minutes=2)

print("\n3. Sending email...")
alert.check_and_alert(current_aqi=165)

print("\n✅ Demo complete! Check your email.")