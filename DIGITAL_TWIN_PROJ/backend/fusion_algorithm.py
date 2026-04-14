import numpy as np
import pandas as pd
from statsmodels.tsa.arima.model import ARIMA
from statsmodels.tsa.holtwinters import ExponentialSmoothing
import warnings
warnings.filterwarnings('ignore')

class FusionAlgorithms:
    """
    Implements 3 algorithms to complement LSTM:
    1. ARIMA - Catches sudden changes
    2. Exponential Smoothing - Recognizes cycles
    3. Moving Average - Stability baseline
    """
    
    def __init__(self):
        self.arima_order = (5, 1, 0)  # (p, d, q) - tuned for air quality
    
    def calculate_aqi_from_pm25(self, pm25):
        """
        Convert PM2.5 to AQI (US EPA formula)
        
        PM2.5 Breakpoints:
        0-12    → AQI 0-50 (Good)
        12.1-35.4 → AQI 51-100 (Moderate)
        35.5-55.4 → AQI 101-150 (Unhealthy for Sensitive)
        55.5-150.4 → AQI 151-200 (Unhealthy)
        150.5-250.4 → AQI 201-300 (Very Unhealthy)
        250.5+ → AQI 301-500 (Hazardous)
        """
        if pm25 <= 12.0:
            return ((50 - 0) / (12.0 - 0.0)) * (pm25 - 0.0) + 0
        elif pm25 <= 35.4:
            return ((100 - 51) / (35.4 - 12.1)) * (pm25 - 12.1) + 51
        elif pm25 <= 55.4:
            return ((150 - 101) / (55.4 - 35.5)) * (pm25 - 35.5) + 101
        elif pm25 <= 150.4:
            return ((200 - 151) / (150.4 - 55.5)) * (pm25 - 55.5) + 151
        elif pm25 <= 250.4:
            return ((300 - 201) / (250.4 - 150.5)) * (pm25 - 150.5) + 201
        else:
            return ((500 - 301) / (500.4 - 250.5)) * (pm25 - 250.5) + 301
    
    def predict_arima(self, pm25_series, steps=36):
        """
        ARIMA prediction
        
        Args:
            pm25_series: List/array of recent PM2.5 values
            steps: How many steps ahead (36 = 6 hours at 10-min intervals)
        
        Returns:
            Predicted AQI value
        """
        try:
            # Use last 50 points for ARIMA
            recent_data = pm25_series[-50:] if len(pm25_series) > 50 else pm25_series
            
            # Fit ARIMA model
            model = ARIMA(recent_data, order=self.arima_order)
            fitted = model.fit()
            
            # Forecast
            forecast = fitted.forecast(steps=steps)
            
            # Take last forecasted value (6 hours ahead)
            predicted_pm25 = forecast[-1]
            
            # Convert to AQI
            predicted_aqi = self.calculate_aqi_from_pm25(predicted_pm25)
            
            return predicted_aqi
            
        except Exception as e:
            print(f"⚠️ ARIMA prediction failed: {e}")
            # Fallback: simple linear extrapolation
            if len(pm25_series) >= 2:
                trend = pm25_series[-1] - pm25_series[-2]
                predicted_pm25 = pm25_series[-1] + (trend * steps)
                return self.calculate_aqi_from_pm25(max(0, predicted_pm25))
            return self.calculate_aqi_from_pm25(pm25_series[-1])
    
    def predict_exponential_smoothing(self, pm25_series, steps=36):
        """
        Exponential Smoothing (Holt-Winters)
        Good for data with trends and seasonality
        
        Args:
            pm25_series: List/array of PM2.5 values
            steps: How many steps ahead
        
        Returns:
            Predicted AQI value
        """
        try:
            # Simple Exponential Smoothing (EWMA)
            # Holt-Winters seasonal components cause mathematical plunges to negative AQI on volatile 10-min IoT data.
            # Using standard EWMA guarantees prediction is bounded within the data range (never drops to exactly 0).
            alpha = 0.3  # Smoothing factor
            
            # Filter out true 0.0s (sensor warmups) to get a realistic starting point
            valid_data = [x for x in pm25_series if x > 0]
            if not valid_data:
                return 0.0
                
            smoothed = valid_data[0]
            for val in pm25_series:
                if val > 0:  # Ignore 0s from sensor dropouts
                    smoothed = alpha * val + (1 - alpha) * smoothed
            
            # Predict ahead by maintaining the last smoothed trend
            predicted_pm25 = smoothed
            
            # Convert to AQI
            predicted_aqi = self.calculate_aqi_from_pm25(max(0, predicted_pm25))
            
            return predicted_aqi
            
        except Exception as e:
            print(f"⚠️ Exponential Smoothing failed: {e}")
            # Fallback: last value
            return self.calculate_aqi_from_pm25(pm25_series[-1])
    
    def predict_moving_average(self, pm25_series, window=72):
        """
        Simple Moving Average
        Provides stability, reduces noise
        
        Args:
            pm25_series: List/array of PM2.5 values
            window: Number of points to average (72 = 12 hours)
        
        Returns:
            Predicted AQI value
        """
        try:
            # Take last 'window' points
            recent = pm25_series[-window:] if len(pm25_series) >= window else pm25_series
            
            # Calculate average
            avg_pm25 = np.mean(recent)
            
            # Convert to AQI
            predicted_aqi = self.calculate_aqi_from_pm25(avg_pm25)
            
            return predicted_aqi
            
        except Exception as e:
            print(f"⚠️ Moving Average failed: {e}")
            return self.calculate_aqi_from_pm25(pm25_series[-1])


# Test function
if __name__ == "__main__":
    print("Testing Fusion Algorithms...")
    
    # Simulate PM2.5 data
    np.random.seed(42)
    pm25_data = 50 + np.random.randn(200) * 10  # ~50 μg/m³ with noise
    
    fusion = FusionAlgorithms()
    
    print("\nTest predictions:")
    print(f"ARIMA:     AQI {fusion.predict_arima(pm25_data):.1f}")
    print(f"ExpSmooth: AQI {fusion.predict_exponential_smoothing(pm25_data):.1f}")
    print(f"MovAvg:    AQI {fusion.predict_moving_average(pm25_data):.1f}")
    
    print("\n✅ Fusion algorithms ready!")