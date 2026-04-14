/* ═══════════════════════════════════════════════════════════════════════
   app.js — Dashboard logic: API polling, WebSocket, chart, gauge
   ═══════════════════════════════════════════════════════════════════════ */

// ── CONFIG ───────────────────────────────────────────────────────────
const API_BASE     = window.location.origin;   // e.g. http://localhost:5000
const POLL_MS      = 5000;                      // poll every 5 seconds
const CHART_HOURS  = 6;

// ── STATE ────────────────────────────────────────────────────────────
let hourlyChart = null;
let lastAqi     = 0;

// ── BOOT ─────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  startClock();
  initHourlyChart();
  fetchSensorData();
  fetchPredictions();
  setInterval(fetchSensorData, POLL_MS);
  setInterval(fetchPredictions, 30000);   // predictions every 30s
  initWebSocket();
});

// ═════════════════════════════════════════════════════════════════════
//  CLOCK
// ═════════════════════════════════════════════════════════════════════
function startClock() {
  const el = document.getElementById('clock');
  function tick() {
    const d = new Date();
    el.textContent = d.toLocaleTimeString('en-IN', { hour12: false });
  }
  tick();
  setInterval(tick, 1000);
}

// ═════════════════════════════════════════════════════════════════════
//  FETCH SENSOR DATA  →  /api/sensors/current
// ═════════════════════════════════════════════════════════════════════
async function fetchSensorData() {
  try {
    const resp = await fetch(API_BASE + '/api/sensors/current');

    if (!resp.ok) {
      setMqttBadge(false);
      return;
    }

    const data = await resp.json();
    setMqttBadge(data.status === 'online');

    // Find the sensor reading (first key that isn't 'nowcast', 'status', etc.)
    let sensor = null;
    for (const key of Object.keys(data)) {
      if (!['nowcast','status','cache_progress','timestamp','error'].includes(key)) {
        sensor = data[key]; break;
      }
    }
    if (sensor) updateSensorUI(sensor);

    // Nowcast AQI
    if (data.nowcast) {
      updateAqiGauge(data.nowcast);
    }

    // Cache progress
    if (data.cache_progress) {
      updateCache(data.cache_progress);
    }

  } catch (err) {
    console.warn('Sensor fetch failed:', err);
    setMqttBadge(false);
  }
}

function updateSensorUI(s) {
  setVal('v-pm25', s.pm25);
  setVal('v-pm10', s.pm10);
  setVal('v-co',   s.co_ugm3);
  setVal('v-no2',  s.no2_ugm3);
  setVal('v-so2',  s.so2_ugm3);
  setVal('v-o3',   s.o3_ugm3);
  setVal('v-temp', s.temperature);
  setVal('v-hum',  s.humidity);

  // Flash effect on update
  document.querySelectorAll('.sensor-item').forEach(el => {
    el.classList.remove('flash');
    void el.offsetWidth;           // trigger reflow
    el.classList.add('flash');
  });
}

function setVal(id, val) {
  const el = document.getElementById(id);
  if (el && val !== undefined && val !== null) {
    el.textContent = Number(val).toFixed(1);
  }
}

// ═════════════════════════════════════════════════════════════════════
//  AQI GAUGE  (canvas arc)
// ═════════════════════════════════════════════════════════════════════
function updateAqiGauge(nowcast) {
  const aqi      = nowcast.aqi || 0;
  const category = nowcast.category || 'Unknown';
  const dominant = nowcast.dominant_pollutant || '';
  lastAqi = aqi;

  // Value
  document.getElementById('aqi-value').textContent = Math.round(aqi);
  document.getElementById('aqi-label').textContent = category;

  // Dominant pollutant
  const domEl = document.getElementById('aqi-dominant');
  if (dominant) domEl.textContent = 'Dominant: ' + dominant;

  // Category badge
  const badge = document.getElementById('aqi-category-badge');
  badge.textContent = category;
  badge.className = 'badge ';
  if (aqi <= 60)       badge.classList.add('badge-good');
  else if (aqi <= 100) badge.classList.add('badge-moderate');
  else if (aqi <= 200) badge.classList.add('badge-unhealthy');
  else                 badge.classList.add('badge-hazardous');

  // Update 3D sensor glow
  if (typeof window.updateSensorGlow === 'function') {
    window.updateSensorGlow(aqi);
  }

  // Draw gauge arc
  drawGaugeArc(aqi);
}

function drawGaugeArc(aqi) {
  const canvas = document.getElementById('aqi-gauge');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const w = canvas.width, h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  const cx = w / 2, cy = h - 10;
  const r  = Math.min(w, h) * 0.42;
  const startAngle = Math.PI;
  const endAngle   = 2 * Math.PI;

  // Background arc
  ctx.beginPath();
  ctx.arc(cx, cy, r, startAngle, endAngle);
  ctx.lineWidth = 12;
  ctx.strokeStyle = 'rgba(255,255,255,0.06)';
  ctx.lineCap = 'round';
  ctx.stroke();

  // Colored arc
  const pct = Math.min(aqi / 500, 1);
  const angle = startAngle + pct * Math.PI;

  const grad = ctx.createLinearGradient(cx - r, cy, cx + r, cy);
  grad.addColorStop(0,   '#34d399');  // green (0-60)
  grad.addColorStop(0.12, '#34d399'); // 60/500 = 0.12
  grad.addColorStop(0.3, '#fbbf24');  // yellow
  grad.addColorStop(0.6, '#fb923c');  // orange
  grad.addColorStop(0.8, '#f87171');  // red
  grad.addColorStop(1,   '#8b0000');  // dark red

  ctx.beginPath();
  ctx.arc(cx, cy, r, startAngle, angle);
  ctx.lineWidth = 12;
  ctx.strokeStyle = grad;
  ctx.lineCap = 'round';
  ctx.stroke();

  // Needle dot
  const nx = cx + r * Math.cos(angle);
  const ny = cy + r * Math.sin(angle);
  ctx.beginPath();
  ctx.arc(nx, ny, 5, 0, 2 * Math.PI);
  ctx.fillStyle = '#fff';
  ctx.fill();
}

// ═════════════════════════════════════════════════════════════════════
//  PREDICTIONS  →  /api/predictions
// ═════════════════════════════════════════════════════════════════════
async function fetchPredictions() {
  try {
    const resp = await fetch(API_BASE + '/api/predictions');
    if (!resp.ok) return;
    const data = await resp.json();

    // Summary
    setVal('p-fusion', data.predicted_6h || data.fusion_value);
    const catEl = document.getElementById('p-category');
    if (catEl) catEl.textContent = data.category || '--';
    const confEl = document.getElementById('p-confidence');
    if (confEl) confEl.textContent = (data.confidence || 0).toFixed(0) + '%';

    // Model bars
    const models = data.models || {};
    const maxVal = Math.max(
      models.lstm || 0, models.arima || 0,
      models.expsmooth || 0, models.movavg || 0, 1
    );

    setBar('bar-lstm',  'bv-lstm',  models.lstm,      maxVal);
    setBar('bar-arima', 'bv-arima', models.arima,     maxVal);
    setBar('bar-exp',   'bv-exp',   models.expsmooth, maxVal);
    setBar('bar-ma',    'bv-ma',    models.movavg,    maxVal);

    // Hourly chart
    if (data.hourly) updateHourlyChart(data.hourly);

  } catch (err) {
    console.warn('Prediction fetch failed:', err);
  }
}

function setBar(barId, valId, val, maxVal) {
  const bar = document.getElementById(barId);
  const lbl = document.getElementById(valId);
  const v = val || 0;
  if (bar) bar.style.width = (v / maxVal * 100).toFixed(1) + '%';
  if (lbl) lbl.textContent = v.toFixed(1);
}

// ═════════════════════════════════════════════════════════════════════
//  HOURLY CHART (Chart.js)
// ═════════════════════════════════════════════════════════════════════
function initHourlyChart() {
  const ctx = document.getElementById('hourly-chart');
  if (!ctx) return;

  hourlyChart = new Chart(ctx, {
    type: 'line',
    data: {
      labels: ['+1h','+2h','+3h','+4h','+5h','+6h'],
      datasets: [{
        label: 'Predicted AQI',
        data: [0,0,0,0,0,0],
        borderColor: '#38bdf8',
        backgroundColor: 'rgba(56,189,248,0.08)',
        borderWidth: 2,
        tension: 0.4,
        fill: true,
        pointRadius: 4,
        pointBackgroundColor: '#38bdf8',
        pointBorderColor: '#0b0e17',
        pointBorderWidth: 2,
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      scales: {
        x: {
          ticks: { color: '#94a3b8', font: { size: 11 } },
          grid:  { color: 'rgba(255,255,255,0.04)' },
        },
        y: {
          beginAtZero: true,
          ticks: { color: '#94a3b8', font: { size: 11 } },
          grid:  { color: 'rgba(255,255,255,0.04)' },
        }
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: 'rgba(17,24,39,0.9)',
          borderColor: 'rgba(56,189,248,0.3)',
          borderWidth: 1,
          titleFont: { family: 'Inter' },
          bodyFont:  { family: 'Inter' },
        }
      }
    }
  });
}

function updateHourlyChart(hourly) {
  if (!hourlyChart) return;
  const labels = []; const values = [];
  for (const [key, val] of Object.entries(hourly)) {
    labels.push(key);
    values.push(val.aqi || 0);
  }
  hourlyChart.data.labels = labels;
  hourlyChart.data.datasets[0].data = values;
  hourlyChart.update('none');
}

// ═════════════════════════════════════════════════════════════════════
//  CACHE PROGRESS
// ═════════════════════════════════════════════════════════════════════
function updateCache(cp) {
  const countEl = document.getElementById('cache-count');
  const maxEl   = document.getElementById('cache-max');
  const pctEl   = document.getElementById('cache-pct');
  const fillEl  = document.getElementById('cache-fill');
  if (countEl) countEl.textContent = cp.readings || 0;
  if (maxEl)   maxEl.textContent   = cp.needed || 30;
  if (pctEl)   pctEl.textContent   = (cp.percent || 0).toFixed(0) + '%';
  if (fillEl)  fillEl.style.width  = (cp.percent || 0) + '%';
}

// ═════════════════════════════════════════════════════════════════════
//  MQTT BADGE
// ═════════════════════════════════════════════════════════════════════
function setMqttBadge(online) {
  const badge = document.getElementById('mqtt-badge');
  if (!badge) return;
  badge.textContent = online ? 'MQTT Online' : 'MQTT Offline';
  badge.className = 'badge ' + (online ? 'badge-online' : 'badge-offline');
}

// ═════════════════════════════════════════════════════════════════════
//  WEBSOCKET (real-time push from Flask-SocketIO)
// ═════════════════════════════════════════════════════════════════════
function initWebSocket() {
  // Load socket.io client dynamically
  const script = document.createElement('script');
  script.src = 'https://cdn.socket.io/4.7.5/socket.io.min.js';
  script.onload = () => {
    try {
      const socket = io(API_BASE, { transports: ['websocket','polling'] });

      socket.on('connect', () => {
        console.log('WebSocket connected');
        setMqttBadge(true);
      });

      socket.on('sensor_update', (data) => {
        console.log('WS sensor_update:', data);
        updateSensorUI(data);
        // Re-fetch nowcast for fresh AQI
        fetchSensorData();
      });

      socket.on('prediction_update', (data) => {
        console.log('WS prediction_update:', data);
        fetchPredictions();
      });

      socket.on('disconnect', () => {
        console.log('WebSocket disconnected');
      });
    } catch (e) {
      console.warn('WebSocket init failed:', e);
    }
  };
  document.head.appendChild(script);
}
