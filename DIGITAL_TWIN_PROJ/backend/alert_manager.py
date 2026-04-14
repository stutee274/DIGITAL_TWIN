"""
═══════════════════════════════════════════════════════════════════════════
ALERT MANAGER - Email notifications to parents when AQI exceeds threshold
═══════════════════════════════════════════════════════════════════════════

Monitors AQI levels and sends email alerts:
  - Threshold: AQI >= 150 (Unhealthy)
  - Persistence: Must exceed threshold for 5 minutes before alerting
  - Rate limit: Max 1 email per hour
  - Recipients: Loaded from data/parents_emails.txt

Author: Stuteelekha Patnaik
Date: April 2026
═══════════════════════════════════════════════════════════════════════════
"""

import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta
from database import Database


class AlertManager:
    """
    Manages air quality alerts and email notifications
    """

    def __init__(self,
                 threshold=150,
                 persistence_minutes=5,
                 email_enabled=True):
        """
        Args:
            threshold: AQI threshold for alerts (default 150 = Unhealthy)
            persistence_minutes: Must exceed threshold for this long before alerting
            email_enabled: Whether to send emails
        """
        self.threshold = threshold
        self.persistence_minutes = persistence_minutes
        self.email_enabled = email_enabled
        self.db = Database()

        # Email config (UPDATE THESE!)
        self.smtp_server = "smtp.gmail.com"
        self.smtp_port = 587
        self.sender_email = "patnaikstutee274@gmail.com"       # CHANGE THIS
        self.sender_password = "vjhl crwf fsva kkzd"        # CHANGE THIS (use App Password)

        # Load parent emails from file
        self.parent_emails = self.load_parent_emails()

        # Track alert state
        self.alert_active = False
        self.alert_start_time = None
        self.last_alert_email = None

    def load_parent_emails(self):
        """Load parent email addresses from file"""
        try:
            with open('data/parents_emails.txt', 'r') as f:
                emails = [line.strip() for line in f
                          if line.strip() and '@' in line and not line.startswith('#')]
            print(f"  Loaded {len(emails)} parent email addresses")
            return emails
        except FileNotFoundError:
            print("  parents_emails.txt not found - creating template")
            import os
            os.makedirs('data', exist_ok=True)
            with open('data/parents_emails.txt', 'w') as f:
                f.write("# Parent Email Addresses (one per line)\n")
                f.write("parent1@gmail.com\n")
                f.write("parent2@gmail.com\n")
            return []

    def check_and_alert(self, current_aqi, predicted_aqi=None):
        """
        Check if alert conditions are met and send notifications

        Args:
            current_aqi: Current AQI value
            predicted_aqi: Predicted 6h AQI (optional)

        Returns:
            True if alert was triggered/active
        """
        # Use predicted AQI if available, otherwise current
        aqi_to_check = predicted_aqi if predicted_aqi else current_aqi

        if aqi_to_check >= self.threshold:
            # Alert condition met

            if not self.alert_active:
                # Alert just started
                self.alert_active = True
                self.alert_start_time = datetime.now()
                print(f"\n  !! ALERT CONDITION MET: AQI {aqi_to_check:.1f} >= {self.threshold}")
                print(f"     Waiting {self.persistence_minutes} min before sending email...")

            else:
                # Alert ongoing - check persistence
                elapsed = datetime.now() - self.alert_start_time
                elapsed_minutes = elapsed.total_seconds() / 60

                if elapsed_minutes >= self.persistence_minutes:
                    # Send email if not already sent recently
                    if not self.last_alert_email or \
                       (datetime.now() - self.last_alert_email).total_seconds() > 3600:
                        # Send email (max once per hour)
                        self.send_alert_email(aqi_to_check)
                        self.last_alert_email = datetime.now()
                    else:
                        print(f"     Alert active but email already sent recently")

            # Log to database
            category = self.get_aqi_category(aqi_to_check)
            message = f"Air quality has reached {category} level (AQI {aqi_to_check:.1f})"
            self.db.insert_alert(
                alert_type=category,
                aqi_value=aqi_to_check,
                message=message,
                email_sent=(self.last_alert_email is not None)
            )

            return True

        else:
            # Alert condition not met
            if self.alert_active:
                print(f"\n  Alert cleared: AQI {aqi_to_check:.1f} < {self.threshold}")
                self.alert_active = False
                self.alert_start_time = None

            return False

    def send_alert_email(self, aqi_value):
        """Send email notification to parents"""
        if not self.email_enabled:
            print("     (Email notifications disabled)")
            return

        if not self.parent_emails:
            print("     No parent email addresses configured")
            return

        category = self.get_aqi_category(aqi_value)

        # Email content
        subject = f"Air Quality Alert: {category} Level"

        body = f"""
Dear Parents,

This is an automated alert from the Digital Twin Air Quality Monitoring System.

ALERT DETAILS:
--------------
Time:     {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
AQI:      {aqi_value:.1f}
Category: {category}
Status:   Air quality has exceeded safe levels

HEALTH RECOMMENDATIONS:
-----------------------
{self.get_health_recommendations(category)}

The system will continue monitoring and alert you when air quality improves.

---
Digital Twin Air Quality Monitor
School Environmental Safety System
"""

        # Send email
        try:
            print(f"\n  Sending alert emails to {len(self.parent_emails)} recipients...")

            msg = MIMEMultipart()
            msg['From'] = self.sender_email
            msg['To'] = ', '.join(self.parent_emails)
            msg['Subject'] = subject
            msg.attach(MIMEText(body, 'plain'))

            with smtplib.SMTP(self.smtp_server, self.smtp_port) as server:
                server.starttls()
                server.login(self.sender_email, self.sender_password)
                server.send_message(msg)

            print(f"  Alert emails sent successfully!")

        except Exception as e:
            print(f"  Email send failed: {e}")
            print("     Check email configuration in alert_manager.py")

    def get_aqi_category(self, aqi):
        """Get AQI category name"""
        if aqi <= 60:  return "Good"
        if aqi <= 100: return "Moderate"
        if aqi <= 150: return "Unhealthy for Sensitive Groups"
        if aqi <= 200: return "Unhealthy"
        if aqi <= 300: return "Very Unhealthy"
        return "Hazardous"

    def get_health_recommendations(self, category):
        """Get health recommendations for category"""
        recommendations = {
            "Good": "Air quality is satisfactory. No health concerns.",
            "Moderate": "Unusually sensitive individuals should consider reducing prolonged outdoor exertion.",
            "Unhealthy for Sensitive Groups": "Children and people with respiratory conditions should limit prolonged outdoor exertion.",
            "Unhealthy": "Everyone should reduce prolonged outdoor exertion. Children and sensitive groups should avoid outdoor activities.",
            "Very Unhealthy": "Everyone should avoid all outdoor exertion. Children should remain indoors.",
            "Hazardous": "Emergency conditions. Everyone should remain indoors with windows closed."
        }
        return recommendations.get(category, "Take precautionary measures.")


if __name__ == "__main__":
    print("Testing Alert Manager...")

    alert_mgr = AlertManager(threshold=150, email_enabled=False)

    # Test scenarios
    print("\n1. Normal AQI (50)")
    alert_mgr.check_and_alert(50)

    print("\n2. High AQI (160)")
    alert_mgr.check_and_alert(160)

    print("\n3. Wait 5 minutes (simulated)")
    alert_mgr.alert_start_time = datetime.now() - timedelta(minutes=6)
    alert_mgr.check_and_alert(165)

    print("\nAlert manager test complete")
