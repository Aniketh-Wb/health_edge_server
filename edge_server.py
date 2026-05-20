from flask import Flask, request, jsonify, session, redirect, url_for, Response
from werkzeug.security import generate_password_hash, check_password_hash
from pymongo import MongoClient
import pandas as pd
from sklearn.tree import DecisionTreeClassifier
import time
import csv
import os
import math
import statistics
import requests
import threading
from datetime import datetime

# ================= MONGODB =================
client = MongoClient("mongodb://localhost:27017/")
db = client["health_monitor"]
collection = db["readings"]

try:
    client.server_info()
    print("✅ MongoDB Connected")
except Exception as e:
    print("❌ MongoDB Error:", e)

app = Flask(__name__)
app.secret_key = "mec_health_monitor_2026"

# ================================================================
#  N8N WEBHOOK CONFIGURATION - UPDATE THIS WITH YOUR N8N WEBHOOK URL
# ================================================================
# To get your n8n webhook URL:
# 1. Open n8n at http://localhost:5678
# 2. Create a new workflow with a Webhook node (POST method, path: health-alert)
# 3. Activate the workflow
# 4. Copy the Production URL (e.g., http://localhost:5678/webhook/health-alert)
N8N_WEBHOOK_URL = "https://aniketh123.app.n8n.cloud/webhook/9af8be43-cd37-4b59-8ced-e7e13e970610"  # ← CHANGE THIS
N8N_ENABLED = True

# ---------------- DATASET ----------------
data = pd.read_csv("health_temperature_dataset.csv")
X = data[['temperature']]
y = data['disease']
model = DecisionTreeClassifier()
model.fit(X, y)
print("Cloud ML model trained successfully", flush=True)

# ---------------- STATE ----------------
request_count   = 0
recent_requests = []
ecg_history     = []   # rolling buffer for ECG waveform (last 50 pts)

# ---------------- LOG FILE ----------------
log_file = "health_log.csv"
if not os.path.exists(log_file):
    with open(log_file, mode="w", newline="") as f:
        csv.writer(f).writerow([
            "Request_No","Temperature","IR_Value",
            "ECG_Value","Heart_Rate","ECG_Condition",
            "Accel_X","Accel_Y","Accel_Z",
            "Gyro_X","Gyro_Y","Gyro_Z",
            "Activity","ECG_Status",
            "Decision_Type","Result","Processing_Time_ms"
        ])

# ================================================================
#  N8N ALERT FUNCTION - SENTS ALERTS TO N8N WEBHOOK
# ================================================================
def send_alert_to_n8n(severity, title, message, data=None):
    """Send alert to n8n webhook"""
    if not N8N_ENABLED:
        return
    
    alert_payload = {
        "severity": severity,  # "info", "warning", "high", "critical"
        "title": title,
        "message": message,
        "timestamp": time.time(),
        "datetime": datetime.now().isoformat(),
        "source": "Flask_Health_Monitor",
        "request_id": request_count
    }
    
    if data:
        alert_payload["data"] = data
    
    def send():
        try:
            response = requests.post(N8N_WEBHOOK_URL, json=alert_payload, timeout=2)
            if response.status_code == 200:
                print(f"✅ [n8n] Alert sent: {severity} - {title}")
            else:
                print(f"⚠️ [n8n] Failed: {response.status_code}")
        except Exception as e:
            print(f"❌ [n8n] Error sending alert: {e}")
    
    # Send in background thread to not block the response
    thread = threading.Thread(target=send)
    thread.daemon = True
    thread.start()

# ================================================================
#  USERS  — hashed passwords
# ================================================================
USERS = {
    "dr.Aniketh": {
        "password":   generate_password_hash("doctor123"),
        "role":       "Doctor",
        "full_name":  "Dr. Aniketh Chandra",
        "department": "Internal Medicine"
    },
    "sri.lakxmi": {
        "password":   generate_password_hash("nurse123"),
        "role":       "Nurse",
        "full_name":  "sri lakxmi",
        "department": "Patient Care Unit"
    },
    "patient": {
        "password":   generate_password_hash("admin123"),
        "role":       "Admin",
        "full_name":  "Ravi Kumar",
        "department": "IT & Systems"
    }
}

# ================================================================
#  NORMAL HUMAN REFERENCE RANGES
# ================================================================
NORMAL_RANGES = {
    "temperature_c": {
        "label":   "Body Temperature",
        "unit":    "°C",
        "unit_f":  "°F",
        "min":     36.1,
        "max":     37.2,
        "optimal": 37.0,
        "low_warn":  35.5,
        "high_warn": 37.5,
        "low_crit":  35.0,
        "high_crit": 38.0,
        "description": "Normal adult oral temperature"
    },
    "heart_rate": {
        "label":   "Heart Rate",
        "unit":    "BPM",
        "min":     60,
        "max":     100,
        "optimal": 72,
        "low_warn":  50,
        "high_warn": 110,
        "low_crit":  40,
        "high_crit": 130,
        "description": "Normal resting heart rate for adults"
    },
    "accel_mag": {
        "label":   "Accel Magnitude (at rest)",
        "unit":    "g",
        "min":     0.85,
        "max":     1.15,
        "optimal": 1.0,
        "low_warn":  0.7,
        "high_warn": 1.5,
        "low_crit":  0.3,
        "high_crit": 3.0,
        "description": "Gravitational force on stationary patient"
    },
    "ecg_adc": {
        "label":   "ECG Signal (ADC)",
        "unit":    "counts",
        "min":     1200,
        "max":     3200,
        "optimal": 2048,
        "low_warn":  800,
        "high_warn": 3600,
        "low_crit":  100,
        "high_crit": 4000,
        "description": "AD8232 output for normal sinus rhythm (12-bit ADC)"
    }
}

# ================================================================
#  ECG CONDITIONS DATABASE
# ================================================================
ECG_CONDITIONS = {
    "Normal Sinus": {
        "severity":    "normal",
        "color":       "#1a7a45",
        "bg":          "#eaf7f0",
        "border":      "#b7e4ce",
        "icon":        "💚",
        "short":       "Normal sinus rhythm detected",
        "description": "Regular heartbeat with consistent P-Q-R-S-T waveform pattern.",
        "signal_char": "Steady, regular ADC values between 1200–3200. Consistent R-peak intervals.",
        "normal_ref":  "60–100 BPM, PR interval 120–200 ms, QRS < 120 ms.",
        "action":      "Continue routine monitoring. No intervention required."
    },
    "Tachycardia": {
        "severity":    "warning",
        "color":       "#d35400",
        "bg":          "#fef6ed",
        "border":      "#fad7a0",
        "icon":        "⚡",
        "short":       "Heart rate too fast (>100 BPM)",
        "description": "Heart beating faster than 100 BPM at rest. May indicate fever, anxiety, dehydration, or cardiac issue.",
        "signal_char": "Shortened R-R intervals. ECG waveform compressed. High-frequency oscillations.",
        "normal_ref":  "Normal resting HR: 60–100 BPM. Tachycardia: >100 BPM.",
        "action":      "Check temperature and hydration. If persistent, notify doctor. Avoid stimulants."
    },
    "Bradycardia": {
        "severity":    "warning",
        "color":       "#1a56c4",
        "bg":          "#e8f0fe",
        "border":      "#c3d4f8",
        "icon":        "🐢",
        "short":       "Heart rate too slow (<60 BPM)",
        "description": "Heart beating slower than 60 BPM. May be normal in athletes, or indicate hypothyroidism, medication effects, or heart block.",
        "signal_char": "Extended R-R intervals. ECG waveform stretched. Low-frequency pattern.",
        "normal_ref":  "Normal resting HR: 60–100 BPM. Bradycardia: <60 BPM.",
        "action":      "Check if patient is on beta-blockers or calcium channel blockers. Monitor for dizziness. Notify doctor if symptomatic."
    },
    "Irregular": {
        "severity":    "warning",
        "color":       "#b7770d",
        "bg":          "#fef9e7",
        "border":      "#fad7a0",
        "icon":        "〰️",
        "short":       "Irregular rhythm detected",
        "description": "Non-uniform heartbeat intervals detected. May indicate atrial fibrillation, ectopic beats, or poor lead contact.",
        "signal_char": "Variable R-R intervals. High signal variance (>400 ADC counts std dev). Inconsistent peak amplitude.",
        "normal_ref":  "Normal: regular R-R intervals ±10%. Irregular: R-R variance >15%.",
        "action":      "Re-check lead placement. Ask patient to remain still. If confirmed irregular, perform 12-lead ECG. Notify doctor immediately."
    },
    "Signal Noise": {
        "severity":    "info",
        "color":       "#6b7c93",
        "bg":          "#f0f4f8",
        "border":      "#dde3ec",
        "icon":        "📶",
        "short":       "High noise in ECG signal",
        "description": "Signal contains excessive electrical interference or motion artifact.",
        "signal_char": "Very high variance with no consistent pattern. Rapid random ADC fluctuations.",
        "normal_ref":  "Clean signal: std deviation < 200 ADC counts in stable window.",
        "action":      "Clean electrodes with alcohol swab. Ensure good skin contact. Ask patient to stay still."
    },
    "No Signal": {
        "severity":    "critical",
        "color":       "#c0392b",
        "bg":          "#fdecea",
        "border":      "#f5b7b1",
        "icon":        "📵",
        "short":       "No ECG signal — leads disconnected",
        "description": "AD8232 lead-off detection triggered. Electrodes may be disconnected, dry, or improperly placed.",
        "signal_char": "ADC reading near 0 or 4095 (rail values). No waveform present.",
        "normal_ref":  "Connected leads produce ADC values between 100–4000 counts.",
        "action":      "Check electrode patches on patient skin. Verify GPIO34 connection. Re-attach leads securely."
    },
    "Flat Line": {
        "severity":    "critical",
        "color":       "#c0392b",
        "bg":          "#fdecea",
        "border":      "#f5b7b1",
        "icon":        "💔",
        "short":       "Flat ECG — possible asystole or lead failure",
        "description": "Signal is present but completely flat with no variation. Could be lead contact issue or, in clinical context, requires immediate assessment.",
        "signal_char": "ADC values clustered in very narrow range (std dev < 10). No peaks detected.",
        "normal_ref":  "Normal signal has R-peak amplitude variation of at least 200 ADC counts.",
        "action":      "⚠️ IMMEDIATELY check patient responsiveness. Verify lead placement. If patient unresponsive — call emergency."
    }
}

# ================================================================
#  HELPERS — ECG Analysis Engine
# ================================================================

def classify_ecg(ecg_val):
    """Simple single-value ECG classification (backward compatibility)."""
    if ecg_val < 100 or ecg_val > 4000:
        return "No Signal"
    elif 1200 <= ecg_val <= 3200:
        return "Normal Sinus"
    else:
        return "Irregular"


def classify_activity(ax, ay, az):
    mag = math.sqrt(ax**2 + ay**2 + az**2)
    if mag > 3.0:   return "Fall Detected"
    elif mag > 1.8: return "Running"
    elif mag > 1.2: return "Walking"
    else:           return "Still"


def analyze_ecg_advanced(ecg_val, heart_rate, ecg_buffer):
    findings = []

    if ecg_val < 100 or ecg_val > 4000:
        return {
            "condition":     "No Signal",
            "confidence":    95,
            "hr_status":     "Unknown",
            "signal_quality":"No Signal",
            "variance":      0,
            "deviation_pct": 0,
            "findings":      ["ADC value at rail — leads disconnected or LOD triggered"]
        }

    if len(ecg_buffer) >= 10:
        buf = list(ecg_buffer)
        try:
            buf_std = statistics.stdev(buf)
        except Exception:
            buf_std = 200
    else:
        buf_std = 200

    variance = round(buf_std ** 2, 1)

    if buf_std < 10:
        signal_quality = "Flat"
        findings.append(f"Signal is flat (std dev = {buf_std:.1f}) — possible asystole or open lead")
    elif buf_std < 50:
        signal_quality = "Poor"
        findings.append(f"Very low signal amplitude (std dev = {buf_std:.1f}) — improve electrode contact")
    elif buf_std > 800:
        signal_quality = "Noisy"
        findings.append(f"High noise/motion artifact (std dev = {buf_std:.1f} > 800 threshold)")
    elif buf_std > 400:
        signal_quality = "Fair"
        findings.append(f"Moderate noise in signal (std dev = {buf_std:.1f})")
    else:
        signal_quality = "Good"

    if buf_std < 10 and ecg_val > 100:
        return {
            "condition":     "Flat Line",
            "confidence":    90,
            "hr_status":     "Unknown",
            "signal_quality": signal_quality,
            "variance":      variance,
            "deviation_pct": 0,
            "findings":      findings
        }

    if buf_std > 800:
        return {
            "condition":     "Signal Noise",
            "confidence":    80,
            "hr_status":     "Unknown",
            "signal_quality": signal_quality,
            "variance":      variance,
            "deviation_pct": 0,
            "findings":      findings
        }

    if heart_rate > 0:
        deviation_pct = round(abs(heart_rate - 72) / 72 * 100, 1)
        if heart_rate > 100:
            hr_status = "Tachycardia"
            findings.append(f"Heart rate {heart_rate} BPM — exceeds normal upper limit of 100 BPM")
            if heart_rate > 130:
                findings.append(f"Severe tachycardia (>{heart_rate} BPM) — immediate assessment needed")
        elif heart_rate < 60:
            hr_status = "Bradycardia"
            findings.append(f"Heart rate {heart_rate} BPM — below normal lower limit of 60 BPM")
            if heart_rate < 40:
                findings.append(f"Severe bradycardia (<40 BPM) — immediate assessment needed")
        else:
            hr_status = "Normal"
            findings.append(f"Heart rate {heart_rate} BPM — within normal range (60–100 BPM)")
    else:
        hr_status = "Unknown"
        deviation_pct = 0

    if buf_std > 300 and signal_quality not in ("Noisy",):
        findings.append(f"Irregular R-R intervals detected (signal variance = {buf_std:.0f})")
        if hr_status == "Tachycardia":
            condition = "Tachycardia"
            confidence = 85
        elif hr_status == "Bradycardia":
            condition = "Bradycardia"
            confidence = 85
        else:
            condition = "Irregular"
            confidence = 78
    elif hr_status == "Tachycardia":
        condition = "Tachycardia"
        confidence = 90
        findings.append("Regular tachycardic rhythm")
    elif hr_status == "Bradycardia":
        condition = "Bradycardia"
        confidence = 90
        findings.append("Regular bradycardic rhythm")
    else:
        condition = "Normal Sinus"
        confidence = 88
        findings.append(f"Regular rhythm, good signal quality (variance = {buf_std:.0f})")

    if ecg_val < 300 or ecg_val > 3800:
        findings.append(f"ECG ADC at edge of range ({ecg_val}) — check lead positioning")

    return {
        "condition": condition,
        "confidence": confidence,
        "hr_status": hr_status,
        "signal_quality": signal_quality,
        "variance": variance,
        "deviation_pct": deviation_pct,
        "findings": findings
    }


def get_vitals_comparison(entry):
    temp_c = entry.get("temperature", 37.0)
    temp_f = round((temp_c * 9/5) + 32, 2)
    hr = entry.get("heart_rate", 0)
    ecg_val = entry.get("ecg_value", 2048)
    ax = entry.get("accel_x", 0)
    ay = entry.get("accel_y", 0)
    az = entry.get("accel_z", 1)
    accel_mag = round(math.sqrt(ax**2 + ay**2 + az**2), 3)

    def status(val, ref):
        if val < ref["low_crit"] or val > ref["high_crit"]:
            return "critical"
        elif val < ref["low_warn"] or val > ref["high_warn"]:
            return "warning"
        elif ref["min"] <= val <= ref["max"]:
            return "normal"
        else:
            return "watch"

    def pct_from_optimal(val, optimal):
        if optimal == 0:
            return 0
        return round(abs(val - optimal) / optimal * 100, 1)

    comparisons = [
        {
            "label": "Body Temperature",
            "icon": "🌡️",
            "patient_val": f"{temp_f}°F ({temp_c}°C)",
            "normal_val": "96.8–98.9°F (36.1–37.2°C)",
            "optimal": "98.6°F (37.0°C)",
            "status": status(temp_c, NORMAL_RANGES["temperature_c"]),
            "deviation": pct_from_optimal(temp_c, 37.0),
            "bar_pct": min(100, max(0, (temp_c - 34) / (42 - 34) * 100)),
            "bar_normal_start": (36.1 - 34) / (42 - 34) * 100,
            "bar_normal_end": (37.2 - 34) / (42 - 34) * 100,
        },
        {
            "label": "Heart Rate",
            "icon": "❤️",
            "patient_val": f"{hr} BPM" if hr > 0 else "No data",
            "normal_val": "60–100 BPM",
            "optimal": "72 BPM",
            "status": status(hr, NORMAL_RANGES["heart_rate"]) if hr > 0 else "info",
            "deviation": pct_from_optimal(hr, 72) if hr > 0 else 0,
            "bar_pct": min(100, max(0, (hr - 30) / (170 - 30) * 100)) if hr > 0 else 0,
            "bar_normal_start": (60 - 30) / (170 - 30) * 100,
            "bar_normal_end": (100 - 30) / (170 - 30) * 100,
        },
        {
            "label": "ECG Signal (ADC)",
            "icon": "📈",
            "patient_val": f"{ecg_val} counts",
            "normal_val": "1200–3200 counts",
            "optimal": "2048 counts (mid-rail)",
            "status": status(ecg_val, NORMAL_RANGES["ecg_adc"]),
            "deviation": pct_from_optimal(ecg_val, 2048),
            "bar_pct": min(100, max(0, ecg_val / 4095 * 100)),
            "bar_normal_start": 1200 / 4095 * 100,
            "bar_normal_end": 3200 / 4095 * 100,
        },
        {
            "label": "Motion (Accel Magnitude)",
            "icon": "🏃",
            "patient_val": f"{accel_mag} g",
            "normal_val": "0.85–1.15 g (at rest)",
            "optimal": "1.0 g",
            "status": status(accel_mag, NORMAL_RANGES["accel_mag"]),
            "deviation": pct_from_optimal(accel_mag, 1.0),
            "bar_pct": min(100, max(0, accel_mag / 4.0 * 100)),
            "bar_normal_start": 0.85 / 4.0 * 100,
            "bar_normal_end": 1.15 / 4.0 * 100,
        }
    ]
    return comparisons

# ================================================================
#  BASE CSS (truncated for brevity - same as your original)
# ================================================================
BASE_CSS = """
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
*, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: 'Inter', sans-serif; background: #f0f4f8; color: #1a2332; min-height: 100vh; }

.topbar {
  background: #fff; border-bottom: 1px solid #dde3ec;
  padding: 0 32px; height: 60px;
  display: flex; align-items: center; justify-content: space-between;
}
.topbar-left { display: flex; align-items: center; gap: 12px; }
.logo-cross {
  width: 32px; height: 32px; background: #1a6fc4; border-radius: 8px;
  display: flex; align-items: center; justify-content: center; position: relative;
}
.logo-cross::before, .logo-cross::after { content:''; position:absolute; background:#fff; border-radius:2px; }
.logo-cross::before { width:14px; height:4px; }
.logo-cross::after  { width:4px;  height:14px; }
.topbar-title    { font-size:15px; font-weight:600; color:#1a2332; }
.topbar-subtitle { font-size:11px; color:#6b7c93; font-family:'IBM Plex Mono',monospace; }
.topbar-right { display:flex; align-items:center; gap:16px; }

.role-badge { display:inline-flex; align-items:center; gap:6px; padding:4px 12px; border-radius:20px; font-size:12px; font-weight:500; font-family:'IBM Plex Mono',monospace; }
.role-Doctor { background:#e8f0fe; color:#1a56c4; border:1px solid #c3d4f8; }
.role-Nurse  { background:#eaf7f0; color:#1a7a45; border:1px solid #b7e4ce; }
.role-Admin  { background:#fef6ed; color:#d35400; border:1px solid #fad7a0; }

.btn-logout { padding:6px 14px; border-radius:6px; font-size:12px; font-weight:500; border:1px solid #dde3ec; background:#fff; color:#6b7c93; cursor:pointer; text-decoration:none; font-family:'Inter',sans-serif; transition:background 0.2s; }
.btn-logout:hover { background:#f0f4f8; }

.page { padding:28px 32px; max-width:1320px; margin:0 auto; }
.section-label { font-size:11px; font-weight:600; letter-spacing:0.8px; text-transform:uppercase; color:#6b7c93; margin-bottom:12px; }

.card { background:#fff; border:1px solid #dde3ec; border-radius:12px; padding:22px; }
.card-title { font-size:12px; font-weight:600; letter-spacing:0.5px; text-transform:uppercase; color:#6b7c93; margin-bottom:18px; padding-bottom:12px; border-bottom:1px solid #eef1f6; }

/* STAT GRID */
.stat-grid { display:grid; grid-template-columns:repeat(6,1fr); gap:14px; margin-bottom:28px; }
.stat-card { background:#fff; border:1px solid #dde3ec; border-radius:12px; padding:18px 20px; position:relative; }
.stat-card-accent { position:absolute; top:0; left:20px; right:20px; height:3px; border-radius:0 0 3px 3px; }
.stat-card-label { font-size:10px; font-weight:600; letter-spacing:0.5px; text-transform:uppercase; color:#6b7c93; margin-bottom:8px; margin-top:6px; }
.stat-card-value { font-size:26px; font-weight:600; font-family:'IBM Plex Mono',monospace; color:#1a2332; line-height:1; }
.stat-card-unit { font-size:11px; color:#6b7c93; margin-top:4px; font-family:'IBM Plex Mono',monospace; }

.status-badge { display:inline-flex; align-items:center; gap:6px; padding:5px 12px; border-radius:20px; font-size:13px; font-weight:500; font-family:'IBM Plex Mono',monospace; }
.status-dot { width:7px; height:7px; border-radius:50%; }
.badge-hypothermia { background:#e8f0fe; color:#1a56c4; border:1px solid #c3d4f8; }
.badge-hypothermia .status-dot { background:#1a56c4; }
.badge-healthy     { background:#eaf7f0; color:#1a7a45; border:1px solid #b7e4ce; }
.badge-healthy .status-dot     { background:#2ecc71; }
.badge-fever       { background:#fdecea; color:#c0392b; border:1px solid #f5b7b1; }
.badge-fever .status-dot       { background:#e74c3c; }
.badge-unknown     { background:#fef9e7; color:#b7770d; border:1px solid #fad7a0; }
.badge-unknown .status-dot     { background:#f39c12; }

/* ECG STATUS BADGES */
.badge-normal-sinus  { background:#eaf7f0; color:#1a7a45; border:1px solid #b7e4ce; }
.badge-normal-sinus .status-dot  { background:#2ecc71; }
.badge-irregular     { background:#fef9e7; color:#b7770d; border:1px solid #fad7a0; }
.badge-irregular .status-dot     { background:#f39c12; }
.badge-no-signal     { background:#f3f4f6; color:#6b7c93; border:1px solid #dde3ec; }
.badge-no-signal .status-dot     { background:#9ca3af; }

/* ACTIVITY BADGES */
.badge-still         { background:#f0f4f8; color:#4a5568; border:1px solid #dde3ec; }
.badge-still .status-dot         { background:#94a3b8; }
.badge-walking       { background:#eaf7f0; color:#1a7a45; border:1px solid #b7e4ce; }
.badge-walking .status-dot       { background:#2ecc71; }
.badge-running       { background:#e8f0fe; color:#1a56c4; border:1px solid #c3d4f8; }
.badge-running .status-dot       { background:#1a6fc4; }
.badge-fall          { background:#fdecea; color:#c0392b; border:1px solid #f5b7b1; }
.badge-fall .status-dot          { background:#e74c3c; animation:blink 0.6s ease-in-out infinite; }

.big-temp { font-size:52px; font-weight:600; font-family:'IBM Plex Mono',monospace; text-align:center; line-height:1; color:#1a2332; margin-bottom:16px; transition:color 0.4s; }
.gauge-track { height:10px; background:#eef1f6; border-radius:5px; overflow:hidden; margin-bottom:8px; }
.gauge-fill  { height:100%; border-radius:5px; transition:width 0.7s cubic-bezier(0.4,0,0.2,1), background 0.4s; }
.gauge-scale { display:flex; justify-content:space-between; font-size:10px; font-family:'IBM Plex Mono',monospace; color:#8a9bb0; margin-bottom:18px; }
.zone-row { display:flex; gap:6px; margin-top:8px; }
.zone { flex:1; padding:8px 6px; border-radius:8px; text-align:center; font-size:10px; font-weight:600; font-family:'IBM Plex Mono',monospace; letter-spacing:0.3px; text-transform:uppercase; }
.zone-hypo   { background:#e8f0fe; color:#1a56c4; }
.zone-normal { background:#eaf7f0; color:#1a7a45; }
.zone-fever  { background:#fdecea; color:#c0392b; }

.routing-row { display:flex; gap:12px; margin-top:18px; }
.routing-card { flex:1; border:1px solid #dde3ec; border-radius:10px; padding:14px; text-align:center; transition:all 0.3s; }
.routing-card.active-edge  { border-color:#1a6fc4; background:#f0f6ff; }
.routing-card.active-cloud { border-color:#e67e22; background:#fef6ed; }
.routing-icon  { font-size:20px; margin-bottom:6px; }
.routing-label { font-size:11px; font-weight:600; letter-spacing:0.5px; text-transform:uppercase; color:#8a9bb0; font-family:'IBM Plex Mono',monospace; }
.routing-card.active-edge  .routing-label { color:#1a6fc4; }
.routing-card.active-cloud .routing-label { color:#e67e22; }
.routing-desc { font-size:10px; color:#8a9bb0; margin-top:3px; }

.lat-section { margin-top:18px; }
.lat-row { display:flex; align-items:center; gap:10px; margin-bottom:10px; }
.lat-label { width:72px; color:#6b7c93; font-family:'IBM Plex Mono',monospace; font-size:11px; }
.lat-track { flex:1; height:6px; background:#eef1f6; border-radius:3px; overflow:hidden; }
.lat-fill  { height:100%; border-radius:3px; transition:width 0.6s ease; }
.lat-val   { width:58px; text-align:right; font-family:'IBM Plex Mono',monospace; font-size:11px; color:#1a2332; }

.chart-wrap { position:relative; height:170px; }

.ir-section { margin-top:18px; }
.ir-value-display { font-size:26px; font-weight:600; font-family:'IBM Plex Mono',monospace; color:#1a6fc4; margin-bottom:8px; }
.ir-track { height:8px; background:#eef1f6; border-radius:4px; overflow:hidden; }
.ir-fill  { height:100%; border-radius:4px; background:linear-gradient(90deg,#5ba4e5,#1a6fc4); transition:width 0.6s ease; }
.ir-label { font-size:11px; color:#8a9bb0; font-family:'IBM Plex Mono',monospace; margin-top:5px; }

/* ECG MONITOR CARD */
.ecg-monitor-card {
  background: #0d1b2a;
  border: 1px solid #1a3a5c;
  border-radius: 12px;
  padding: 22px;
}
.ecg-monitor-card .card-title {
  color: #4a9eda;
  border-bottom-color: #1a3a5c;
}
.ecg-wrap { position:relative; height:160px; }
.ecg-info-row {
  display: flex; align-items: center; justify-content: space-between;
  margin-top: 14px; padding-top: 14px; border-top: 1px solid #1a3a5c;
}
.ecg-stat-label { font-size:10px; color:#4a9eda; font-family:'IBM Plex Mono',monospace; text-transform:uppercase; letter-spacing:0.6px; margin-bottom:5px; }
.ecg-stat-value { font-size:24px; font-weight:600; font-family:'IBM Plex Mono',monospace; color:#00e5a0; }
.ecg-stat-unit  { font-size:11px; color:#4a9eda; font-family:'IBM Plex Mono',monospace; }

/* MOTION CARD */
.axis-row { display:flex; align-items:center; gap:10px; margin-bottom:10px; }
.axis-label { width:28px; font-size:11px; font-weight:700; font-family:'IBM Plex Mono',monospace; }
.axis-label.x { color:#e74c3c; }
.axis-label.y { color:#2ecc71; }
.axis-label.z { color:#1a6fc4; }
.axis-track { flex:1; height:8px; background:#eef1f6; border-radius:4px; overflow:hidden; position:relative; }
.axis-fill  { height:100%; border-radius:4px; transition:width 0.5s ease; }
.axis-fill.x { background: linear-gradient(90deg, #f9a8a8, #e74c3c); }
.axis-fill.y { background: linear-gradient(90deg, #a8f0c6, #2ecc71); }
.axis-fill.z { background: linear-gradient(90deg, #a8c8f0, #1a6fc4); }
.axis-val  { width:56px; text-align:right; font-family:'IBM Plex Mono',monospace; font-size:11px; color:#1a2332; }

.gyro-grid { display:grid; grid-template-columns:repeat(3,1fr); gap:10px; margin-top:16px; }
.gyro-cell { background:#f7f9fc; border:1px solid #eef1f6; border-radius:8px; padding:10px; text-align:center; }
.gyro-axis { font-size:10px; font-weight:700; font-family:'IBM Plex Mono',monospace; margin-bottom:4px; }
.gyro-axis.x { color:#e74c3c; }
.gyro-axis.y { color:#2ecc71; }
.gyro-axis.z { color:#1a6fc4; }
.gyro-val  { font-size:15px; font-weight:600; font-family:'IBM Plex Mono',monospace; color:#1a2332; }
.gyro-unit { font-size:9px; color:#8a9bb0; font-family:'IBM Plex Mono',monospace; }

.log-table { width:100%; border-collapse:collapse; font-size:13px; }
.log-table th { text-align:left; padding:10px 12px; font-size:11px; font-weight:600; letter-spacing:0.4px; text-transform:uppercase; color:#6b7c93; border-bottom:1px solid #eef1f6; background:#fafbfc; }
.log-table td { padding:10px 12px; border-bottom:1px solid #f3f5f8; color:#1a2332; font-family:'IBM Plex Mono',monospace; font-size:12px; }
.log-table tr:hover td { background:#f7f9fc; }
.log-table tr.latest td { background:#f0f6ff; }
.decision-tag { display:inline-block; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:500; }
.tag-edge  { background:#e8f0fe; color:#1a56c4; }
.tag-cloud { background:#fef6ed; color:#d35400; }

.live-pill { display:flex; align-items:center; gap:6px; background:#eaf7f0; border:1px solid #b7e4ce; border-radius:20px; padding:4px 12px; font-size:12px; font-weight:500; color:#1a7a45; font-family:'IBM Plex Mono',monospace; }
.live-dot { width:7px; height:7px; background:#2ecc71; border-radius:50%; animation:blink 1.4s ease-in-out infinite; }
@keyframes blink { 0%,100%{opacity:1} 50%{opacity:0.3} }

.main-grid { display:grid; grid-template-columns:1fr 1fr; gap:20px; margin-bottom:20px; }

.footer { text-align:center; font-size:11px; color:#8a9bb0; padding:20px 0 8px; font-family:'IBM Plex Mono',monospace; border-top:1px solid #dde3ec; margin-top:8px; }
.access-denied { background:#fdecea; border:1px solid #f5b7b1; border-radius:10px; padding:20px; text-align:center; color:#c0392b; font-size:13px; font-weight:500; }

/* ECG ANALYSIS SECTION STYLES */
.ecg-condition-banner {
  border-radius:14px; overflow:hidden; border:1px solid #dde3ec;
  margin-bottom:16px;
}
.ecg-banner-header {
  padding:18px 22px; display:flex; align-items:center; gap:16px;
}
.ecg-banner-icon { font-size:36px; flex-shrink:0; }
.ecg-banner-main { flex:1; }
.ecg-banner-name { font-size:18px; font-weight:700; margin-bottom:4px; }
.ecg-banner-short { font-size:13px; opacity:0.85; }
.ecg-banner-right { display:flex; flex-direction:column; align-items:flex-end; gap:6px; }
.ecg-conf-pill { font-size:11px; font-weight:700; padding:4px 12px; border-radius:20px; background:rgba(255,255,255,0.25); }
.ecg-squal-pill { font-size:11px; font-weight:600; padding:3px 10px; border-radius:20px; background:rgba(255,255,255,0.2); }

.ecg-banner-body { padding:20px 22px; background:#fff; }
.ecg-detail-grid { display:grid; grid-template-columns:1fr 1fr 1fr; gap:20px; }
.ecg-detail-section { }
.ecg-detail-title { font-size:10px; font-weight:700; text-transform:uppercase; letter-spacing:0.6px; color:#6b7c93; margin-bottom:10px; padding-bottom:6px; border-bottom:1px solid #f0f4f8; }
.ecg-detail-text { font-size:12px; color:#4a5568; line-height:1.7; }
.ecg-findings-list { list-style:none; padding:0; margin:0; }
.ecg-findings-list li { display:flex; gap:8px; padding:4px 0; border-bottom:1px solid #f7f9fc; font-size:12px; color:#1a2332; line-height:1.5; }
.ecg-findings-list li:last-child { border-bottom:none; }
.finding-dot { width:6px; height:6px; border-radius:50%; flex-shrink:0; margin-top:5px; }
.ecg-action-box { background:#f7f9fc; border-radius:8px; padding:12px 14px; font-size:12px; color:#1a2332; line-height:1.6; border-left:3px solid #1a6fc4; }

.hr-deviation-bar { margin-top:12px; }
.hr-dev-label { font-size:11px; color:#6b7c93; font-family:'IBM Plex Mono',monospace; margin-bottom:6px; }
.hr-dev-track { height:12px; background:#eef1f6; border-radius:6px; overflow:visible; position:relative; margin-bottom:4px; }
.hr-dev-normal-zone { position:absolute; height:100%; background:rgba(46,204,113,0.2); border:1px solid rgba(46,204,113,0.4); border-radius:4px; }
.hr-dev-marker { position:absolute; top:-4px; width:4px; height:20px; border-radius:2px; transform:translateX(-50%); transition:left 0.6s ease; }
.hr-dev-scale { display:flex; justify-content:space-between; font-size:9px; font-family:'IBM Plex Mono',monospace; color:#8a9bb0; }

/* VITALS VS NORMAL COMPARISON STYLES */
.comparison-grid { display:grid; grid-template-columns:repeat(2,1fr); gap:16px; }
.comparison-card { background:#fff; border:1px solid #dde3ec; border-radius:12px; padding:18px 20px; }
.comp-header { display:flex; align-items:center; justify-content:space-between; margin-bottom:14px; }
.comp-icon-title { display:flex; align-items:center; gap:8px; }
.comp-icon { font-size:20px; }
.comp-label { font-size:13px; font-weight:600; color:#1a2332; }
.comp-status-pill { font-size:10px; font-weight:700; padding:3px 10px; border-radius:20px; text-transform:uppercase; letter-spacing:0.4px; }
.comp-status-normal   { background:#eaf7f0; color:#1a7a45; border:1px solid #b7e4ce; }
.comp-status-warning  { background:#fef9e7; color:#b7770d; border:1px solid #fad7a0; }
.comp-status-critical { background:#fdecea; color:#c0392b; border:1px solid #f5b7b1; }
.comp-status-watch    { background:#e8f0fe; color:#1a56c4; border:1px solid #c3d4f8; }
.comp-status-info     { background:#f3f4f6; color:#6b7c93; border:1px solid #dde3ec; }

.comp-range-wrap { margin-bottom:14px; }
.comp-range-track { height:16px; background:#eef1f6; border-radius:8px; position:relative; overflow:visible; margin-bottom:5px; }
.comp-normal-zone { position:absolute; height:100%; border-radius:6px; background:rgba(46,204,113,0.25); border:1px solid rgba(46,204,113,0.5); top:0; }
.comp-patient-marker { position:absolute; top:50%; transform:translate(-50%,-50%); width:14px; height:14px; border-radius:50%; border:2px solid #fff; box-shadow:0 2px 6px rgba(0,0,0,0.2); transition:left 0.6s ease; z-index:2; }
.comp-scale-row { display:flex; justify-content:space-between; font-size:9px; font-family:'IBM Plex Mono',monospace; color:#8a9bb0; }

.comp-values { display:flex; gap:0; border:1px solid #eef1f6; border-radius:8px; overflow:hidden; margin-bottom:10px; }
.comp-val-cell { flex:1; padding:10px 12px; text-align:center; }
.comp-val-cell:first-child { border-right:1px solid #eef1f6; }
.comp-val-heading { font-size:9px; font-weight:600; text-transform:uppercase; letter-spacing:0.5px; color:#8a9bb0; margin-bottom:5px; font-family:'IBM Plex Mono',monospace; }
.comp-val-number { font-size:15px; font-weight:700; font-family:'IBM Plex Mono',monospace; color:#1a2332; }
.comp-val-ref { font-size:11px; font-weight:500; font-family:'IBM Plex Mono',monospace; color:#2ecc71; }

.comp-deviation { font-size:11px; color:#6b7c93; display:flex; align-items:center; gap:6px; font-family:'IBM Plex Mono',monospace; }
.comp-dev-number { font-weight:700; }
.comp-dev-ok    { color:#1a7a45; }
.comp-dev-warn  { color:#b7770d; }
.comp-dev-crit  { color:#c0392b; }
</style>
"""

# ================================================================
#  LOGIN PAGE
# ================================================================
LOGIN_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>MEC Health Monitor — Login</title>
""" + BASE_CSS + """
<style>
body { display:flex; flex-direction:column; align-items:center; justify-content:center; min-height:100vh; background:#f0f4f8; }
.login-wrap { width:100%; max-width:420px; padding:24px; }
.login-header { text-align:center; margin-bottom:32px; }
.login-logo { width:56px; height:56px; background:#1a6fc4; border-radius:14px; display:flex; align-items:center; justify-content:center; margin:0 auto 16px; position:relative; }
.login-logo::before, .login-logo::after { content:''; position:absolute; background:#fff; border-radius:2px; }
.login-logo::before { width:22px; height:6px; }
.login-logo::after  { width:6px;  height:22px; }
.login-title { font-size:20px; font-weight:600; color:#1a2332; margin-bottom:4px; }
.login-subtitle { font-size:12px; color:#6b7c93; font-family:'IBM Plex Mono',monospace; }
.login-card { background:#fff; border:1px solid #dde3ec; border-radius:14px; padding:32px; }
.field { margin-bottom:20px; }
.field label { display:block; font-size:12px; font-weight:600; letter-spacing:0.4px; text-transform:uppercase; color:#6b7c93; margin-bottom:7px; }
.field input { width:100%; padding:10px 14px; border-radius:8px; border:1px solid #dde3ec; font-size:14px; font-family:'Inter',sans-serif; color:#1a2332; background:#fff; outline:none; transition:border-color 0.2s; }
.field input:focus { border-color:#1a6fc4; box-shadow:0 0 0 3px rgba(26,111,196,0.1); }
.btn-login { width:100%; padding:11px; border-radius:8px; background:#1a6fc4; color:#fff; font-size:14px; font-weight:600; border:none; cursor:pointer; font-family:'Inter',sans-serif; transition:background 0.2s; }
.btn-login:hover { background:#1560ad; }
.error-msg { background:#fdecea; border:1px solid #f5b7b1; border-radius:8px; padding:10px 14px; font-size:13px; color:#c0392b; margin-bottom:20px; text-align:center; }
.login-footer { text-align:center; margin-top:20px; font-size:11px; color:#8a9bb0; font-family:'IBM Plex Mono',monospace; }
</style>
</head>
<body>
<div class="login-wrap">
  <div class="login-header">
    <div class="login-logo"></div>
    <div class="login-title">MEC Health Monitor</div>
    <div class="login-subtitle">IIITDM Kancheepuram &nbsp;·&nbsp; EC22B1024</div>
  </div>
  <div class="login-card">
    {error_block}
    <form method="POST" action="/login">
      <div class="field"><label>Username</label><input type="text" name="username" placeholder="Enter your username" required autofocus></div>
      <div class="field"><label>Password</label><input type="password" name="password" placeholder="Enter your password" required></div>
      <button class="btn-login" type="submit">Sign In</button>
    </form>
  </div>
  <div class="login-footer">Real-Time Health Monitoring System Using MEC &nbsp;·&nbsp; March 2026</div>
</div>
</body>
</html>"""

# ================================================================
#  WELCOME PAGE
# ================================================================
def make_welcome(user):
    role       = user["role"]
    full_name  = user["full_name"]
    department = user["department"]
    role_icon  = {"Doctor":"👨‍⚕️","Nurse":"👩‍⚕️","Admin":"🔧"}.get(role,"👤")
    role_desc  = {
        "Doctor": "You have full access — vitals, ECG, motion analysis, diagnostics, latency, and complete logs.",
        "Nurse":  "You have access to live patient vitals, ECG monitoring, and health status.",
        "Admin":  "You have access to system statistics, sensor data, technical logs, and performance data."
    }.get(role, "")

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Welcome — MEC Health Monitor</title>{BASE_CSS}
<style>
body {{ display:flex; flex-direction:column; align-items:center; justify-content:center; min-height:100vh; background:#f0f4f8; }}
.welcome-wrap {{ width:100%; max-width:520px; padding:24px; text-align:center; }}
.welcome-card {{ background:#fff; border:1px solid #dde3ec; border-radius:16px; padding:40px 36px; }}
.welcome-icon {{ font-size:52px; margin-bottom:16px; }}
.welcome-name {{ font-size:22px; font-weight:600; color:#1a2332; margin-bottom:6px; }}
.welcome-dept {{ font-size:13px; color:#6b7c93; margin-bottom:20px; font-family:'IBM Plex Mono',monospace; }}
.welcome-divider {{ height:1px; background:#eef1f6; margin:20px 0; }}
.welcome-desc {{ font-size:14px; color:#4a5568; line-height:1.6; margin-bottom:28px; }}
.btn-dashboard {{ display:inline-block; padding:12px 32px; border-radius:8px; background:#1a6fc4; color:#fff; font-size:14px; font-weight:600; text-decoration:none; font-family:'Inter',sans-serif; transition:background 0.2s; }}
.btn-dashboard:hover {{ background:#1560ad; }}
.auto-redirect {{ font-size:11px; color:#8a9bb0; margin-top:16px; font-family:'IBM Plex Mono',monospace; }}
</style></head><body>
<div class="welcome-wrap"><div class="welcome-card">
  <div class="welcome-icon">{role_icon}</div>
  <div class="welcome-name">Welcome, {full_name}</div>
  <div class="welcome-dept"><span class="role-badge role-{role}">{role}</span>&nbsp;&nbsp;{department}</div>
  <div class="welcome-divider"></div>
  <div class="welcome-desc">{role_desc}</div>
  <a href="/dashboard" class="btn-dashboard">Go to Dashboard</a>
  <div class="auto-redirect" id="countdown">Redirecting in 4 seconds...</div>
</div></div>
<script>
let s=4; const el=document.getElementById('countdown');
const t=setInterval(()=>{{ s--; el.textContent=s>0?'Redirecting in '+s+' seconds...':'Redirecting...'; if(s<=0){{clearInterval(t);window.location.href='/dashboard';}} }},1000);
</script></body></html>"""

# ================================================================
#  DASHBOARD HTML
# ================================================================
def make_dashboard(user):
    role      = user["role"]
    full_name = user["full_name"]

    show_latency = role in ("Doctor", "Admin")
    show_log     = role in ("Doctor", "Admin")
    show_ir      = role in ("Doctor", "Admin")
    show_ecg     = role in ("Doctor", "Nurse", "Admin")
    show_motion  = role in ("Doctor", "Admin")
    show_ecg_analysis    = role in ("Doctor", "Nurse")
    show_vitals_compare  = role in ("Doctor", "Nurse")

    # ── latency section ──────────────────────────────────────
    latency_section = """
      <div class="lat-section">
        <div class="card-title" style="margin-top:16px">Response Latency</div>
        <div class="lat-row">
          <span class="lat-label">Current</span>
          <div class="lat-track"><div class="lat-fill" id="lat-cur" style="width:0%;background:#1a6fc4"></div></div>
          <span class="lat-val" id="lat-cur-val">-- ms</span>
        </div>
        <div class="lat-row">
          <span class="lat-label">Avg Edge</span>
          <div class="lat-track"><div class="lat-fill" id="lat-edge" style="width:0%;background:#2ecc71"></div></div>
          <span class="lat-val" id="lat-edge-val">-- ms</span>
        </div>
        <div class="lat-row">
          <span class="lat-label">Avg Cloud</span>
          <div class="lat-track"><div class="lat-fill" id="lat-cloud" style="width:0%;background:#e67e22"></div></div>
          <span class="lat-val" id="lat-cloud-val">-- ms</span>
        </div>
      </div>""" if show_latency else ""

    # ── IR section ───────────────────────────────────────────
    ir_section = """
      <div class="ir-section">
        <div class="card-title">IR Sensor Reading (MAX30102)</div>
        <div class="ir-value-display" id="ir-value">--</div>
        <div class="ir-track"><div class="ir-fill" id="ir-bar" style="width:0%"></div></div>
        <div class="ir-label">Raw ADC count &nbsp;·&nbsp; Range: 500 – 90,000</div>
      </div>""" if show_ir else ""

    # ── chart section ────────────────────────────────────────
    chart_section = """
      <div class="card-title">Temperature History (last 20 readings)</div>
      <div class="chart-wrap"><canvas id="tempChart"></canvas></div>""" if role in ("Doctor","Nurse") else """
      <div class="card-title">System Overview</div>
      <div style="font-size:13px;color:#6b7c93;line-height:1.8;font-family:'IBM Plex Mono',monospace">
        Edge Server &nbsp;·&nbsp; Flask 2.3 + Python 3.10<br>
        ML Model &nbsp;&nbsp;&nbsp;·&nbsp; Decision Tree Classifier<br>
        Hardware &nbsp;&nbsp;&nbsp;·&nbsp; ESP32 + DS18B20 + MAX30102<br>
        New Hardware&nbsp;·&nbsp; AD8232 ECG + MPU6050 IMU<br>
        Network &nbsp;&nbsp;&nbsp;&nbsp;·&nbsp; 2.4 GHz Wi-Fi (same subnet)<br>
        Polling &nbsp;&nbsp;&nbsp;&nbsp;·&nbsp; Every 2 seconds
      </div>
      <canvas id="tempChart" style="display:none"></canvas>"""

    # ── ECG section ────────────────────────────────────
    ecg_section = """
  <div class="section-label">ECG Monitoring — AD8232 Module</div>
  <div class="main-grid" style="margin-bottom:20px">

    <div class="ecg-monitor-card">
      <div class="card-title" style="color:#4a9eda;border-bottom-color:#1a3a5c">
        ECG Signal Waveform &nbsp;·&nbsp; Last 50 Readings
      </div>
      <div class="ecg-wrap"><canvas id="ecgChart"></canvas></div>
      <div class="ecg-info-row">
        <div>
          <div class="ecg-stat-label">ECG Status</div>
          <div id="ecg-status-badge" style="margin-top:5px">
            <span class="status-badge badge-no-signal"><span class="status-dot"></span>Waiting...</span>
          </div>
        </div>
        <div style="text-align:center">
          <div class="ecg-stat-label">Heart Rate</div>
          <div class="ecg-stat-value" id="hr-value">--</div>
          <div class="ecg-stat-unit">BPM</div>
        </div>
        <div style="text-align:right">
          <div class="ecg-stat-label">Raw ADC</div>
          <div class="ecg-stat-value" id="ecg-raw-val" style="font-size:18px;color:#4a9eda">--</div>
          <div class="ecg-stat-unit">0 – 4095</div>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">ECG History Chart</div>
      <div style="position:relative;height:170px"><canvas id="ecgHistChart"></canvas></div>
      <div style="margin-top:14px;padding:12px;background:#f7f9fc;border-radius:8px;border:1px solid #eef1f6">
        <div style="font-size:10px;font-weight:600;letter-spacing:0.5px;text-transform:uppercase;color:#6b7c93;margin-bottom:6px">AD8232 — Sensor Notes</div>
        <div style="font-size:12px;color:#4a5568;line-height:1.7;font-family:'IBM Plex Mono',monospace">
          Interface&nbsp;·&nbsp; Analog → ESP32 ADC (GPIO34)<br>
          Output&nbsp;&nbsp;&nbsp;·&nbsp; 0 – 4095 (12-bit ADC)<br>
          LOD+/LOD- ·&nbsp; Lead-off detection pins<br>
          SDN pin&nbsp;&nbsp;·&nbsp; Shutdown (active low)
        </div>
      </div>
    </div>

  </div>""" if show_ecg else ""

    # ── Motion section ────────────────────────────────
    motion_section = """
  <div class="section-label">Motion Analysis — MPU6050 (Accel + Gyro)</div>
  <div class="main-grid" style="margin-bottom:20px">

    <div class="card">
      <div class="card-title">Accelerometer (g-force)</div>

      <div class="axis-row">
        <span class="axis-label x">X</span>
        <div class="axis-track"><div class="axis-fill x" id="accel-x-bar" style="width:50%"></div></div>
        <span class="axis-val" id="accel-x-val">0.00 g</span>
      </div>
      <div class="axis-row">
        <span class="axis-label y">Y</span>
        <div class="axis-track"><div class="axis-fill y" id="accel-y-bar" style="width:50%"></div></div>
        <span class="axis-val" id="accel-y-val">0.00 g</span>
      </div>
      <div class="axis-row">
        <span class="axis-label z">Z</span>
        <div class="axis-track"><div class="axis-fill z" id="accel-z-bar" style="width:50%"></div></div>
        <span class="axis-val" id="accel-z-val">1.00 g</span>
      </div>

      <div style="margin-top:16px;padding-top:14px;border-top:1px solid #eef1f6;display:flex;align-items:center;justify-content:space-between">
        <div>
          <div style="font-size:10px;font-weight:600;letter-spacing:0.5px;text-transform:uppercase;color:#6b7c93;margin-bottom:6px">Magnitude</div>
          <div style="font-size:22px;font-weight:600;font-family:'IBM Plex Mono',monospace;color:#1a2332" id="accel-mag">-- g</div>
        </div>
        <div style="text-align:right">
          <div style="font-size:10px;font-weight:600;letter-spacing:0.5px;text-transform:uppercase;color:#6b7c93;margin-bottom:6px">Activity</div>
          <div id="activity-badge">
            <span class="status-badge badge-still"><span class="status-dot"></span>Waiting...</span>
          </div>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">Gyroscope (°/s) &amp; Sensor Info</div>

      <div class="gyro-grid">
        <div class="gyro-cell">
          <div class="gyro-axis x">GYRO-X</div>
          <div class="gyro-val" id="gyro-x-val">--</div>
          <div class="gyro-unit">deg/s</div>
        </div>
        <div class="gyro-cell">
          <div class="gyro-axis y">GYRO-Y</div>
          <div class="gyro-val" id="gyro-y-val">--</div>
          <div class="gyro-unit">deg/s</div>
        </div>
        <div class="gyro-cell">
          <div class="gyro-axis z">GYRO-Z</div>
          <div class="gyro-val" id="gyro-z-val">--</div>
          <div class="gyro-unit">deg/s</div>
        </div>
      </div>

      <div style="margin-top:16px;padding:12px;background:#f7f9fc;border-radius:8px;border:1px solid #eef1f6">
        <div style="font-size:10px;font-weight:600;letter-spacing:0.5px;text-transform:uppercase;color:#6b7c93;margin-bottom:6px">MPU6050 — Sensor Notes</div>
        <div style="font-size:12px;color:#4a5568;line-height:1.7;font-family:'IBM Plex Mono',monospace">
          Interface &nbsp;·&nbsp; I²C (SDA=GPIO21, SCL=GPIO22)<br>
          Accel Range·&nbsp; ±2g / ±4g / ±8g / ±16g<br>
          Gyro Range &nbsp;·&nbsp; ±250 / ±500 / ±2000 °/s<br>
          Supply&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;·&nbsp; 3.3V (ESP32 compatible)
        </div>
      </div>

      <div style="margin-top:12px;position:relative;height:80px"><canvas id="accelHistChart"></canvas></div>
    </div>

  </div>""" if show_motion else ""

    # ── NEW: ECG Abnormality Analysis section ─────────────────
    ecg_analysis_section = """
  <div class="section-label">ECG Abnormality Analysis &nbsp;·&nbsp; <span id="ecg-condition-label" style="color:#1a6fc4;font-size:11px">Waiting for data...</span></div>
  <div id="ecg-analysis-panel">
    <div style="background:#fff;border:1px solid #dde3ec;border-radius:14px;padding:48px 24px;text-align:center;color:#8a9bb0;font-family:'IBM Plex Mono',monospace">
      <div style="font-size:32px;margin-bottom:12px">📈</div>
      <div style="font-size:14px;color:#4a5568;font-weight:500;margin-bottom:6px">ECG Analysis Engine</div>
      <div style="font-size:12px">Waiting for ECG data — analysis will appear automatically after first reading.</div>
    </div>
  </div>""" if show_ecg_analysis else ""

    # ── NEW: Vitals vs Normal Comparison section ──────────────
    vitals_compare_section = """
  <div class="section-label">Patient Vitals vs Normal Reference Values</div>
  <div id="vitals-compare-panel">
    <div style="background:#fff;border:1px solid #dde3ec;border-radius:14px;padding:48px 24px;text-align:center;color:#8a9bb0;font-family:'IBM Plex Mono',monospace">
      <div style="font-size:32px;margin-bottom:12px">📊</div>
      <div style="font-size:14px;color:#4a5568;font-weight:500;margin-bottom:6px">Vitals Comparison</div>
      <div style="font-size:12px">Waiting for sensor data — comparison will appear automatically.</div>
    </div>
  </div>""" if show_vitals_compare else ""

    # ── log section ──────────────────────────────────────────
    log_section = """
  <div class="section-label">Request Log</div>
  <div class="card" style="padding:0;overflow:hidden">
    <table class="log-table">
      <thead>
        <tr>
          <th>Req #</th><th>Temp</th><th>IR</th>
          <th>ECG</th><th>HR</th><th>ECG Condition</th>
          <th>Activity</th><th>Decision</th><th>Diagnosis</th><th>Time</th>
        </tr>
      </thead>
      <tbody id="log-tbody">
        <tr><td colspan="10" style="text-align:center;padding:24px;color:#8a9bb0;font-family:sans-serif">Waiting for sensor data...</td></tr>
      </tbody>
    </table>
  </div>""" if show_log else ""

    nurse_note = """
  <div style="background:#fef9e7;border:1px solid #fad7a0;border-radius:10px;padding:14px 18px;margin-bottom:20px;font-size:13px;color:#b7770d">
    <strong>Nurse View:</strong> Showing live vitals, ECG analysis, and normal range comparison. Contact doctor for full diagnostic details and motion analysis.
  </div>""" if role == "Nurse" else ""

    # ── Chart.js init (includes new sections) ─────────────────
    chart_js = """
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.0/chart.umd.min.js"></script>
<script>
// ── TEMP CHART ──
const ctx = document.getElementById('tempChart').getContext('2d');
const chart = new Chart(ctx, {
  type:'line',
  data:{ labels:[], datasets:[{ label:'Temperature', data:[], borderColor:'#1a6fc4', backgroundColor:'rgba(26,111,196,0.07)', borderWidth:2, pointRadius:5, pointBackgroundColor:'#1a6fc4', pointBorderColor:'#fff', pointBorderWidth:2, fill:true, tension:0.4 }] },
  options:{ responsive:true, maintainAspectRatio:false, plugins:{legend:{display:false}},
    scales:{
      x:{ticks:{color:'#8a9bb0',font:{family:'IBM Plex Mono',size:10}},grid:{color:'#eef1f6'}},
      y:{min:68,max:108,ticks:{color:'#8a9bb0',font:{family:'IBM Plex Mono',size:10},callback:v=>v+'°F'},grid:{color:'#eef1f6'}}
    }}
});
function updateChart(h){
  chart.data.labels=h.map(r=>'#'+r.request_no);
  chart.data.datasets[0].data=h.map(r=>parseFloat(((parseFloat(r.temperature)*9/5)+32).toFixed(2)));
  chart.data.datasets[0].pointBackgroundColor=h.map(r=>gaugeColor(r.result));
  chart.update('none');
}

// ── ECG WAVEFORM CHART ──
const ecgWrap = document.getElementById('ecgChart');
let ecgChart = null;
if(ecgWrap){
  ecgChart = new Chart(ecgWrap.getContext('2d'), {
    type:'line',
    data:{ labels:[], datasets:[{
      label:'ECG', data:[],
      borderColor:'#00e5a0', backgroundColor:'rgba(0,229,160,0.05)',
      borderWidth:1.5, pointRadius:0, fill:true, tension:0.3
    }]},
    options:{ responsive:true, maintainAspectRatio:false,
      plugins:{legend:{display:false}},
      animation:{duration:0},
      scales:{
        x:{display:false},
        y:{min:0,max:4095,
           ticks:{color:'#4a9eda',font:{family:'IBM Plex Mono',size:9}},
           grid:{color:'rgba(74,158,218,0.15)'},
           border:{color:'rgba(74,158,218,0.2)'}}
      }
    }
  });
}
function updateEcgChart(history){
  if(!ecgChart) return;
  ecgChart.data.labels = history.map((_,i)=>i);
  ecgChart.data.datasets[0].data = history;
  ecgChart.update('none');
}

// ── ECG HISTORY LINE CHART ──
const ecgHistWrap = document.getElementById('ecgHistChart');
let ecgHistChart = null;
if(ecgHistWrap){
  ecgHistChart = new Chart(ecgHistWrap.getContext('2d'),{
    type:'line',
    data:{labels:[],datasets:[{label:'ECG',data:[],borderColor:'#e74c3c',backgroundColor:'rgba(231,76,60,0.07)',borderWidth:1.5,pointRadius:0,fill:true,tension:0.4}]},
    options:{responsive:true,maintainAspectRatio:false,
      plugins:{legend:{display:false}},animation:{duration:0},
      scales:{
        x:{display:false},
        y:{min:0,max:4095,ticks:{color:'#8a9bb0',font:{family:'IBM Plex Mono',size:9}},grid:{color:'#eef1f6'}}
      }
    }
  });
}

// ── ACCEL HISTORY MINI CHART ──
const aHistWrap = document.getElementById('accelHistChart');
let accelHistChart = null;
if(aHistWrap){
  accelHistChart = new Chart(aHistWrap.getContext('2d'),{
    type:'line',
    data:{labels:[],datasets:[
      {label:'X',data:[],borderColor:'#e74c3c',borderWidth:1.5,pointRadius:0,fill:false,tension:0.3},
      {label:'Y',data:[],borderColor:'#2ecc71',borderWidth:1.5,pointRadius:0,fill:false,tension:0.3},
      {label:'Z',data:[],borderColor:'#1a6fc4',borderWidth:1.5,pointRadius:0,fill:false,tension:0.3}
    ]},
    options:{responsive:true,maintainAspectRatio:false,
      plugins:{legend:{display:false}},animation:{duration:0},
      scales:{
        x:{display:false},
        y:{min:-3,max:3,ticks:{color:'#8a9bb0',font:{family:'IBM Plex Mono',size:8}},grid:{color:'#eef1f6'}}
      }
    }
  });
}

// ── DECISION CHART ──
const dctx = document.getElementById('decisionChart');
const decisionChart = dctx ? new Chart(dctx.getContext('2d'),{
  type:'doughnut',
  data:{labels:['Edge','Cloud'],datasets:[{data:[0,0],backgroundColor:['#1a6fc4','#e67e22'],borderColor:['#fff','#fff'],borderWidth:3,hoverOffset:6}]},
  options:{responsive:true,maintainAspectRatio:false,cutout:'65%',
    plugins:{legend:{display:false},
      tooltip:{callbacks:{label:function(c){const total=c.dataset.data.reduce((a,b)=>a+b,0);const pct=total>0?Math.round(c.parsed/total*100):0;return ` ${c.label}: ${c.parsed} (${pct}%)`;}}}}
  }
}) : null;

// ── HELPERS ──
function pad(n){ return String(n).padStart(2,'0'); }
function tick(){ const d=new Date(); document.getElementById('clock').textContent=pad(d.getHours())+':'+pad(d.getMinutes())+':'+pad(d.getSeconds()); }
tick(); setInterval(tick,1000);

function badgeClass(r){
  if(r==='Hypothermia') return 'badge-hypothermia';
  if(r==='Healthy')     return 'badge-healthy';
  if(r==='Fever')       return 'badge-fever';
  return 'badge-unknown';
}
function dotColor(r){
  if(r==='Hypothermia') return '#1a56c4';
  if(r==='Healthy')     return '#2ecc71';
  if(r==='Fever')       return '#e74c3c';
  return '#f39c12';
}
function gaugeColor(r){
  if(r==='Hypothermia') return '#1a56c4';
  if(r==='Healthy')     return '#2ecc71';
  if(r==='Fever')       return '#e74c3c';
  return '#f39c12';
}
function ecgBadge(s){
  const m = {
    'Normal Sinus': ['badge-healthy','#2ecc71'],
    'Tachycardia':  ['badge-unknown','#e67e22'],
    'Bradycardia':  ['badge-hypothermia','#1a56c4'],
    'Irregular':    ['badge-unknown','#f39c12'],
    'Signal Noise': ['badge-no-signal','#9ca3af'],
    'No Signal':    ['badge-no-signal','#9ca3af'],
    'Flat Line':    ['badge-fever','#e74c3c']
  };
  return m[s] || ['badge-no-signal','#9ca3af'];
}
function activityBadge(a){
  const m={'Still':['badge-still','⬜'],'Walking':['badge-walking','🚶'],'Running':['badge-running','🏃'],'Fall Detected':['badge-fall','⚠️']};
  return m[a] || ['badge-unknown','❓'];
}

function updateDecisionChart(history){
  if(!decisionChart) return;
  const edge=history.filter(r=>r.decision_type==='Edge').length;
  const cloud=history.filter(r=>r.decision_type==='Cloud').length;
  decisionChart.data.datasets[0].data=[edge,cloud];
  decisionChart.update('none');
  const el=document.getElementById('edge-count-label');
  const cl=document.getElementById('cloud-count-label');
  if(el) el.textContent=edge;
  if(cl) cl.textContent=cloud;
}

// ================================================================
//  ECG ANALYSIS PANEL RENDERER  (NEW — Feature 1)
// ================================================================
const ECG_CONDITION_COLORS = {
  'Normal Sinus': ['#1a7a45','#eaf7f0'],
  'Tachycardia':  ['#d35400','#fef6ed'],
  'Bradycardia':  ['#1a56c4','#e8f0fe'],
  'Irregular':    ['#b7770d','#fef9e7'],
  'Signal Noise': ['#6b7c93','#f0f4f8'],
  'No Signal':    ['#c0392b','#fdecea'],
  'Flat Line':    ['#c0392b','#fdecea']
};

function renderEcgAnalysis(ecgAnalysis){
  const panel = document.getElementById('ecg-analysis-panel');
  const label = document.getElementById('ecg-condition-label');
  if(!panel || !ecgAnalysis) return;

  const cond   = ecgAnalysis.condition || 'No Signal';
  const colors = ECG_CONDITION_COLORS[cond] || ['#6b7c93','#f0f4f8'];
  const info   = ecgAnalysis.condition_info || {};

  if(label) {
    label.textContent = cond;
    label.style.color = colors[0];
  }

  const findings = ecgAnalysis.findings || [];
  const findingItems = findings.map(f => `
    <li><span class="finding-dot" style="background:${colors[0]}"></span>${f}</li>`).join('');

  const devPct = ecgAnalysis.deviation_pct || 0;
  const devCls = devPct < 10 ? 'comp-dev-ok' : devPct < 25 ? 'comp-dev-warn' : 'comp-dev-crit';

  // HR deviation bar (30–170 BPM range)
  const hr = ecgAnalysis.hr_val || 0;
  const hrBarPct   = hr > 0 ? Math.min(100,Math.max(0,(hr-30)/(170-30)*100)) : 50;
  const normStart  = (60-30)/(170-30)*100;
  const normEnd    = (100-30)/(170-30)*100;
  const markerColor = {Normal:'#2ecc71', Tachycardia:'#e67e22', Bradycardia:'#1a6fc4', Unknown:'#9ca3af'}[ecgAnalysis.hr_status||'Unknown'] || '#9ca3af';

  panel.innerHTML = `
  <div class="ecg-condition-banner" style="border-color:${colors[0]}20">
    <div class="ecg-banner-header" style="background:linear-gradient(135deg,${colors[1]},${colors[1]}aa);border-bottom:3px solid ${colors[0]}">
      <div class="ecg-banner-icon">${info.icon || '📈'}</div>
      <div class="ecg-banner-main">
        <div class="ecg-banner-name" style="color:${colors[0]}">${cond}</div>
        <div class="ecg-banner-short" style="color:${colors[0]}">${info.short || ''}</div>
      </div>
      <div class="ecg-banner-right">
        <div class="ecg-conf-pill" style="color:${colors[0]}">${ecgAnalysis.confidence || '--'}% confidence</div>
        <div class="ecg-squal-pill" style="color:${colors[0]}">Signal: ${ecgAnalysis.signal_quality || '--'}</div>
      </div>
    </div>

    <div class="ecg-banner-body">
      <div class="ecg-detail-grid">

        <div class="ecg-detail-section">
          <div class="ecg-detail-title">🩺 Clinical Description</div>
          <div class="ecg-detail-text" style="margin-bottom:12px">${info.description || 'N/A'}</div>
          <div class="ecg-detail-title" style="margin-top:12px">📡 Signal Characteristics</div>
          <div class="ecg-detail-text">${info.signal_char || 'N/A'}</div>
        </div>

        <div class="ecg-detail-section">
          <div class="ecg-detail-title">📋 Diagnostic Findings</div>
          <ul class="ecg-findings-list">${findingItems || '<li><span class="finding-dot" style="background:#9ca3af"></span>No findings yet — accumulating data...</li>'}</ul>

          <div class="hr-deviation-bar" style="margin-top:14px">
            <div class="hr-dev-label">Heart Rate Position: ${hr > 0 ? hr+' BPM' : 'No data'} &nbsp;·&nbsp; <span class="${devCls}">${devPct}% from optimal (72 BPM)</span></div>
            <div class="hr-dev-track">
              <div class="hr-dev-normal-zone" style="left:${normStart}%;width:${normEnd-normStart}%"></div>
              <div class="hr-dev-marker" style="left:${hrBarPct}%;background:${markerColor}"></div>
            </div>
            <div class="hr-dev-scale"><span>30</span><span>60</span><span>100</span><span>130</span><span>170 BPM</span></div>
          </div>
        </div>

        <div class="ecg-detail-section">
          <div class="ecg-detail-title">📏 Normal Reference</div>
          <div class="ecg-detail-text" style="margin-bottom:12px">${info.normal_ref || 'N/A'}</div>
          <div class="ecg-detail-title" style="margin-top:12px">🏥 Recommended Action</div>
          <div class="ecg-action-box" style="border-left-color:${colors[0]}">${info.action || 'Continue monitoring.'}</div>
        </div>

      </div>
    </div>
  </div>`;
}

// ================================================================
//  VITALS COMPARISON PANEL RENDERER  (NEW — Feature 2)
// ================================================================
function renderVitalsComparison(comparisons){
  const panel = document.getElementById('vitals-compare-panel');
  if(!panel || !comparisons || !comparisons.length) return;

  const STATUS_STYLES = {
    normal:   { pill:'comp-status-normal',   color:'#1a7a45', dot:'#2ecc71' },
    warning:  { pill:'comp-status-warning',  color:'#b7770d', dot:'#f39c12' },
    critical: { pill:'comp-status-critical', color:'#c0392b', dot:'#e74c3c' },
    watch:    { pill:'comp-status-watch',    color:'#1a56c4', dot:'#1a6fc4' },
    info:     { pill:'comp-status-info',     color:'#6b7c93', dot:'#9ca3af' }
  };

  const STATUS_LABELS = {
    normal:'Normal', warning:'Warning', critical:'Critical', watch:'Watch', info:'No Data'
  };

  const cards = comparisons.map(c => {
    const st  = STATUS_STYLES[c.status] || STATUS_STYLES.info;
    const dev = c.deviation || 0;
    const devCls = dev < 5 ? 'comp-dev-ok' : dev < 20 ? 'comp-dev-warn' : 'comp-dev-crit';
    const markerColor = {normal:'#2ecc71',warning:'#f39c12',critical:'#e74c3c',watch:'#1a6fc4',info:'#9ca3af'}[c.status] || '#9ca3af';

    return `
    <div class="comparison-card">
      <div class="comp-header">
        <div class="comp-icon-title">
          <span class="comp-icon">${c.icon}</span>
          <span class="comp-label">${c.label}</span>
        </div>
        <span class="comp-status-pill ${st.pill}">${STATUS_LABELS[c.status] || c.status}</span>
      </div>

      <div class="comp-range-wrap">
        <div class="comp-range-track">
          <div class="comp-normal-zone" style="left:${c.bar_normal_start}%;width:${c.bar_normal_end - c.bar_normal_start}%"></div>
          <div class="comp-patient-marker" style="left:${c.bar_pct}%;background:${markerColor}"></div>
        </div>
        <div class="comp-scale-row">
          <span>Min</span>
          <span style="color:#2ecc71;font-weight:600">Normal zone</span>
          <span>Max</span>
        </div>
      </div>

      <div class="comp-values">
        <div class="comp-val-cell">
          <div class="comp-val-heading">Patient Value</div>
          <div class="comp-val-number" style="color:${st.color}">${c.patient_val}</div>
        </div>
        <div class="comp-val-cell">
          <div class="comp-val-heading">Normal Range</div>
          <div class="comp-val-ref">${c.normal_val}</div>
        </div>
      </div>

      <div class="comp-deviation">
        <span class="status-dot" style="background:${markerColor};width:7px;height:7px;border-radius:50%;display:inline-block;flex-shrink:0"></span>
        <span>Optimal: ${c.optimal}</span>
        <span style="margin-left:auto" class="comp-dev-number ${devCls}">${dev > 0 ? dev+'% from optimal' : 'At optimal'}</span>
      </div>
    </div>`;
  }).join('');

  panel.innerHTML = `<div class="comparison-grid">${cards}</div>`;
}

// ── MAIN POLL ──
async function fetchData(){
  try{
    const res  = await fetch('/dashboard-data');
    const data = await res.json();
    if(data.total===0) return;
    const l = data.latest;

    const toF = c => ((parseFloat(c)*9/5)+32).toFixed(2);

    // ── STAT CARDS ──
    document.getElementById('card-temp').textContent    = toF(l.temperature);
    document.getElementById('card-total').textContent   = data.total;
    document.getElementById('card-latency').textContent = l.processing_time_ms;
    document.getElementById('card-status').innerHTML    =
      `<span class="status-badge ${badgeClass(l.result)}"><span class="status-dot" style="background:${dotColor(l.result)}"></span>${l.result}</span>`;

    const hrEl = document.getElementById('card-hr');
    if(hrEl) hrEl.textContent = l.heart_rate || '--';
    const actEl = document.getElementById('card-activity');
    if(actEl){
      const [aBadge, aIcon] = activityBadge(l.activity);
      actEl.innerHTML = `<span class="status-badge ${aBadge}" style="font-size:12px"><span class="status-dot"></span>${aIcon} ${l.activity||'--'}</span>`;
    }

    // ── GAUGE ──
    const temp=parseFloat(l.temperature);
    const pct=Math.min(100,Math.max(0,((temp-20)/22)*100));
    const gt=document.getElementById('gauge-temp');
    gt.textContent=parseFloat(toF(l.temperature)).toFixed(2)+' °F'; gt.style.color=gaugeColor(l.result);
    const gf=document.getElementById('gauge-fill');
    gf.style.width=pct+'%'; gf.style.background=gaugeColor(l.result);

    // ── ROUTING ──
    const isEdge=l.decision_type==='Edge';
    document.getElementById('pill-edge').className ='routing-card'+(isEdge?' active-edge':'');
    document.getElementById('pill-cloud').className='routing-card'+(!isEdge?' active-cloud':'');

    // ── LATENCY ──
    const maxL=200,cur=parseFloat(l.processing_time_ms);
    const lc=document.getElementById('lat-cur');
    if(lc){lc.style.width=Math.min(100,cur/maxL*100)+'%';document.getElementById('lat-cur-val').textContent=cur+' ms';}
    if(data.avg_edge_latency!==null){const le=document.getElementById('lat-edge');if(le){le.style.width=Math.min(100,data.avg_edge_latency/maxL*100)+'%';document.getElementById('lat-edge-val').textContent=data.avg_edge_latency+' ms';}}
    if(data.avg_cloud_latency!==null){const lcloud=document.getElementById('lat-cloud');if(lcloud){lcloud.style.width=Math.min(100,data.avg_cloud_latency/maxL*100)+'%';document.getElementById('lat-cloud-val').textContent=data.avg_cloud_latency+' ms';}}

    // ── IR ──
    const irEl=document.getElementById('ir-value');
    const irBar=document.getElementById('ir-bar');
    if(irEl){irEl.textContent=parseInt(l.ir_value).toLocaleString();irBar.style.width=Math.min(100,parseInt(l.ir_value)/90000*100)+'%';}

    // ── ECG ──
    const ecgRaw=document.getElementById('ecg-raw-val');
    const hrDisp=document.getElementById('hr-value');
    const ecgStatusEl=document.getElementById('ecg-status-badge');
    if(ecgRaw) ecgRaw.textContent=l.ecg_value||'--';
    if(hrDisp) hrDisp.textContent=l.heart_rate||'--';
    if(ecgStatusEl && l.ecg_condition){
      const [eBadge,eDot]=ecgBadge(l.ecg_condition);
      ecgStatusEl.innerHTML=`<span class="status-badge ${eBadge}"><span class="status-dot" style="background:${eDot}"></span>${l.ecg_condition}</span>`;
    }
    if(data.ecg_history) updateEcgChart(data.ecg_history);
    if(ecgHistChart && data.ecg_history){
      ecgHistChart.data.labels=data.ecg_history.map((_,i)=>i);
      ecgHistChart.data.datasets[0].data=data.ecg_history;
      ecgHistChart.update('none');
    }

    // ── MOTION ──
    const ax=parseFloat(l.accel_x||0), ay=parseFloat(l.accel_y||0), az=parseFloat(l.accel_z||1);
    const gx=parseFloat(l.gyro_x||0), gy=parseFloat(l.gyro_y||0), gz=parseFloat(l.gyro_z||0);
    const mag=Math.sqrt(ax*ax+ay*ay+az*az);
    const toBar = v => Math.min(100,Math.max(0,(v+2)/4*100));
    const axBar=document.getElementById('accel-x-bar'); if(axBar) axBar.style.width=toBar(ax)+'%';
    const ayBar=document.getElementById('accel-y-bar'); if(ayBar) ayBar.style.width=toBar(ay)+'%';
    const azBar=document.getElementById('accel-z-bar'); if(azBar) azBar.style.width=toBar(az)+'%';
    const axV=document.getElementById('accel-x-val'); if(axV) axV.textContent=ax.toFixed(2)+' g';
    const ayV=document.getElementById('accel-y-val'); if(ayV) ayV.textContent=ay.toFixed(2)+' g';
    const azV=document.getElementById('accel-z-val'); if(azV) azV.textContent=az.toFixed(2)+' g';
    const magEl=document.getElementById('accel-mag'); if(magEl) magEl.textContent=mag.toFixed(2)+' g';
    const gxV=document.getElementById('gyro-x-val'); if(gxV) gxV.textContent=gx.toFixed(1);
    const gyV=document.getElementById('gyro-y-val'); if(gyV) gyV.textContent=gy.toFixed(1);
    const gzV=document.getElementById('gyro-z-val'); if(gzV) gzV.textContent=gz.toFixed(1);
    const actBadgeEl=document.getElementById('activity-badge');
    if(actBadgeEl && l.activity){
      const [aBadge,aIcon]=activityBadge(l.activity);
      actBadgeEl.innerHTML=`<span class="status-badge ${aBadge}"><span class="status-dot"></span>${aIcon} ${l.activity}</span>`;
    }
    if(accelHistChart && data.history){
      accelHistChart.data.labels=data.history.map(r=>'#'+r.request_no);
      accelHistChart.data.datasets[0].data=data.history.map(r=>parseFloat(r.accel_x||0));
      accelHistChart.data.datasets[1].data=data.history.map(r=>parseFloat(r.accel_y||0));
      accelHistChart.data.datasets[2].data=data.history.map(r=>parseFloat(r.accel_z||1));
      accelHistChart.update('none');
    }

    // ── NEW: ECG Analysis panel ──
    if(data.ecg_analysis) renderEcgAnalysis(data.ecg_analysis);

    // ── NEW: Vitals comparison panel ──
    if(data.vitals_comparison) renderVitalsComparison(data.vitals_comparison);

    // ── TEMP CHART ──
    updateChart(data.history);
    updateDecisionChart(data.full_history || data.history);

    // ── LOG TABLE ──
    const tbody=document.getElementById('log-tbody');
    if(tbody){
      tbody.innerHTML='';
      [...data.history].reverse().forEach((r,i)=>{
        const tr=document.createElement('tr');
        if(i===0) tr.className='latest';
        const [aBadge,aIcon]=activityBadge(r.activity);
        const ecgC=r.ecg_condition||r.ecg_status||'--';
        const [eb,ed]=ecgBadge(ecgC);
        tr.innerHTML=`
          <td style="color:#6b7c93">${r.request_no}</td>
          <td style="color:${gaugeColor(r.result)};font-weight:500">${((parseFloat(r.temperature)*9/5)+32).toFixed(2)}°F</td>
          <td>${parseInt(r.ir_value).toLocaleString()}</td>
          <td style="color:#1a6fc4">${r.ecg_value||'--'}</td>
          <td style="color:#00c48c;font-weight:600">${r.heart_rate||'--'}</td>
          <td><span class="status-badge ${eb}" style="font-size:10px;padding:2px 7px"><span class="status-dot" style="background:${ed}"></span>${ecgC}</span></td>
          <td><span class="status-badge ${aBadge}" style="font-size:10px;padding:2px 7px"><span class="status-dot"></span>${aIcon} ${r.activity||'--'}</span></td>
          <td><span class="decision-tag ${r.decision_type==='Edge'?'tag-edge':'tag-cloud'}">${r.decision_type}</span></td>
          <td><span class="status-badge ${badgeClass(r.result)}" style="font-size:11px;padding:3px 9px"><span class="status-dot" style="background:${dotColor(r.result)}"></span>${r.result}</span></td>
          <td style="color:#6b7c93">${r.processing_time_ms} ms</td>`;
        tbody.appendChild(tr);
      });
    }
  } catch(e){ console.log('waiting...'); }
}
fetchData(); setInterval(fetchData, 2000);
</script>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>MEC Health Monitor — Dashboard</title>
{BASE_CSS}
</head>
<body>

<div class="topbar">
  <div class="topbar-left">
    <div class="logo-cross"></div>
    <div>
      <div class="topbar-title">MEC Health Monitoring System</div>
      <div class="topbar-subtitle">IIITDM Kancheepuram &nbsp;·&nbsp; EC22B1024 &nbsp;·&nbsp; Edge–Cloud Hybrid &nbsp;·&nbsp; ECG + IMU Enabled</div>
    </div>
  </div>
  <div class="topbar-right">
    <div class="live-pill"><div class="live-dot"></div>Live</div>
    <span class="role-badge role-{role}">{role}</span>
    <span style="font-size:13px;color:#1a2332;font-weight:500">{full_name}</span>
    <div id="clock" style="font-family:'IBM Plex Mono',monospace;font-size:12px;color:#6b7c93">--:--:--</div>
    <a href="/logout" class="btn-logout">Sign Out</a>
  </div>
</div>

<div class="page">
  {nurse_note}

  <!-- ── 6-CARD STAT ROW ── -->
  <div class="section-label">Patient Vitals Overview</div>
  <div class="stat-grid">
    <div class="stat-card">
      <div class="stat-card-accent" style="background:#1a6fc4"></div>
      <div class="stat-card-label">Body Temperature</div>
      <div class="stat-card-value" id="card-temp">--</div>
      <div class="stat-card-unit">degrees Fahrenheit</div>
    </div>
    <div class="stat-card">
      <div class="stat-card-accent" style="background:#2ecc71"></div>
      <div class="stat-card-label">Health Status</div>
      <div id="card-status" style="margin-top:8px">
        <span class="status-badge badge-unknown"><span class="status-dot"></span>Waiting...</span>
      </div>
    </div>
    <!-- Heart Rate -->
    <div class="stat-card">
      <div class="stat-card-accent" style="background:#e74c3c"></div>
      <div class="stat-card-label">Heart Rate</div>
      <div class="stat-card-value" id="card-hr" style="color:#e74c3c">--</div>
      <div class="stat-card-unit">BPM · AD8232</div>
    </div>
    <!-- Activity -->
    <div class="stat-card">
      <div class="stat-card-accent" style="background:#9b59b6"></div>
      <div class="stat-card-label">Activity</div>
      <div id="card-activity" style="margin-top:8px">
        <span class="status-badge badge-still"><span class="status-dot"></span>Waiting...</span>
      </div>
    </div>
    <div class="stat-card">
      <div class="stat-card-accent" style="background:#8e44ad"></div>
      <div class="stat-card-label">Total Requests</div>
      <div class="stat-card-value" id="card-total">0</div>
      <div class="stat-card-unit">processed</div>
    </div>
    <div class="stat-card">
      <div class="stat-card-accent" style="background:#e67e22"></div>
      <div class="stat-card-label">Last Response</div>
      <div class="stat-card-value" id="card-latency">--</div>
      <div class="stat-card-unit">milliseconds</div>
    </div>
  </div>

  <!-- ── TEMP + IR ── -->
  <div class="section-label">Temperature &amp; IR Monitoring</div>
  <div class="main-grid">
    <div class="card">
      <div class="card-title">Temperature Gauge &amp; Routing</div>
      <div class="big-temp" id="gauge-temp">-- °F</div>
      <div class="gauge-track"><div class="gauge-fill" id="gauge-fill" style="width:0%;background:#1a6fc4"></div></div>
      <div class="gauge-scale">
        <span>68°F</span><span>77°F</span><span>86°F</span><span>95°F</span><span>100.4°F</span><span>107.6°F</span>
      </div>
      <div class="zone-row">
        <div class="zone zone-hypo">Hypothermia &lt;95°F</div>
        <div class="zone zone-normal">Normal 96.8–101.3°F</div>
        <div class="zone zone-fever">Fever &gt;100.4°F</div>
      </div>
      <div class="routing-row">
        <div class="routing-card" id="pill-edge">
          <div class="routing-icon">⚡</div>
          <div class="routing-label">Edge Decision</div>
          <div class="routing-desc">Flask MEC Server</div>
        </div>
        <div class="routing-card" id="pill-cloud">
          <div class="routing-icon">☁</div>
          <div class="routing-label">Cloud ML</div>
          <div class="routing-desc">Decision Tree</div>
        </div>
      </div>
      {latency_section}
    </div>
    <div class="card">
      {chart_section}
      {ir_section}
    </div>
  </div>

  <!-- ── ECG SECTION ── -->
  {ecg_section}

  <!-- ── MOTION SECTION ── -->
  {motion_section}

  <!-- ══ NEW: ECG ABNORMALITY ANALYSIS ══ -->
  {ecg_analysis_section}

  <!-- ══ NEW: VITALS VS NORMAL COMPARISON ══ -->
  {vitals_compare_section}

  <!-- ── ANALYTICS + DOWNLOAD ── -->
  <div class="section-label">Analytics &amp; Reports</div>
  <div style="display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-bottom:20px">
    <div class="card">
      <div class="card-title">Edge vs Cloud Decision Count</div>
      <div style="position:relative;height:200px"><canvas id="decisionChart"></canvas></div>
      <div style="display:flex;gap:20px;margin-top:14px;justify-content:center;font-size:12px;font-family:'IBM Plex Mono',monospace">
        <div style="display:flex;align-items:center;gap:6px">
          <div style="width:10px;height:10px;border-radius:2px;background:#1a6fc4"></div>
          <span style="color:#6b7c93">Edge — <span id="edge-count-label">0</span> requests</span>
        </div>
        <div style="display:flex;align-items:center;gap:6px">
          <div style="width:10px;height:10px;border-radius:2px;background:#e67e22"></div>
          <span style="color:#6b7c93">Cloud — <span id="cloud-count-label">0</span> requests</span>
        </div>
      </div>
    </div>
    <div class="card">
      <div class="card-title">Download Report</div>
      <p style="font-size:13px;color:#4a5568;line-height:1.7;margin-bottom:20px">
        Export all sensor readings including ECG and motion data from this session.
      </p>
      <a href="/download/csv" style="display:flex;align-items:center;gap:12px;padding:14px 18px;border-radius:10px;border:1px solid #dde3ec;background:#fafbfc;text-decoration:none;color:#1a2332;margin-bottom:12px;font-size:13px;font-weight:500">
        <div style="width:36px;height:36px;border-radius:8px;background:#eaf7f0;display:flex;align-items:center;justify-content:center;font-size:18px">📄</div>
        <div><div style="font-weight:600">Download CSV</div><div style="font-size:11px;color:#6b7c93;font-family:'IBM Plex Mono',monospace">Spreadsheet · Excel / Google Sheets</div></div>
      </a>
      <a href="/download/pdf" target="_blank" style="display:flex;align-items:center;gap:12px;padding:14px 18px;border-radius:10px;border:1px solid #dde3ec;background:#fafbfc;text-decoration:none;color:#1a2332;font-size:13px;font-weight:500">
        <div style="width:36px;height:36px;border-radius:8px;background:#fdecea;display:flex;align-items:center;justify-content:center;font-size:18px">🖨️</div>
        <div><div style="font-weight:600">Download PDF</div><div style="font-size:11px;color:#6b7c93;font-family:'IBM Plex Mono',monospace">Print-ready report</div></div>
      </a>
    </div>
  </div>

  {log_section}

  <div class="footer">
    Real-Time Health Monitoring System Using MEC &nbsp;·&nbsp;
    IIITDM Kancheepuram &nbsp;·&nbsp; March 2026 &nbsp;·&nbsp; Auto-refreshing every 2s
  </div>
</div>

{chart_js}
</body>
</html>"""
# ================================================================
#  AUTH ROUTES
# ================================================================
@app.route('/')
def index():
    if 'username' in session: return redirect(url_for('welcome'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET','POST'])
def login():
    error = ""
    if request.method == 'POST':
        username = request.form.get('username','').strip()
        password = request.form.get('password','').strip()
        user = USERS.get(username)
        if user and check_password_hash(user['password'], password):
            session['username'] = username
            return redirect(url_for('welcome'))
        error = "Invalid username or password. Please try again."
    error_block = f'<div class="error-msg">{error}</div>' if error else ''
    return LOGIN_HTML.replace('{error_block}', error_block)

@app.route('/welcome')
def welcome():
    if 'username' not in session: return redirect(url_for('login'))
    return make_welcome(USERS[session['username']])

@app.route('/dashboard')
def dashboard():
    if 'username' not in session: return redirect(url_for('login'))
    return make_dashboard(USERS[session['username']])

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))
# ================================================================
#  DASHBOARD DATA API
# ================================================================
@app.route('/dashboard-data')
def dashboard_data():
    if 'username' not in session:
        return jsonify({"error": "unauthorized"}), 401

    # PRIMARY: in-memory recent_requests
    if not recent_requests:
        try:
            mongo_total = collection.count_documents({})
            if mongo_total == 0:
                return jsonify({"total": 0})
            docs = list(collection.find().sort("_id", -1).limit(20))
            for d in docs: d["_id"] = str(d["_id"])
            docs    = docs[::-1]
            latest  = docs[-1]
            history = docs
            total   = mongo_total
        except Exception as e:
            print(f"[MongoDB] dashboard_data fallback: {e}")
            return jsonify({"total": 0})
    else:
        latest  = recent_requests[-1]
        history = recent_requests[-20:]
        try:
            total = collection.count_documents({})
            if total == 0:
                total = len(recent_requests)
        except:
            total = len(recent_requests)

    edge_times  = [r["processing_time_ms"] for r in history if r.get("decision_type") == "Edge"]
    cloud_times = [r["processing_time_ms"] for r in history if r.get("decision_type") == "Cloud"]

    # ── ECG Advanced Analysis ─────────────────────────────────
    ecg_analysis_raw = analyze_ecg_advanced(
        ecg_val    = latest.get("ecg_value", 0),
        heart_rate = latest.get("heart_rate", 0),
        ecg_buffer = ecg_history
    )
    # Attach condition info from ECG_CONDITIONS dict
    cond_info = ECG_CONDITIONS.get(ecg_analysis_raw["condition"], {})
    ecg_analysis = {
        **ecg_analysis_raw,
        "hr_val":        latest.get("heart_rate", 0),
        "condition_info": cond_info
    }

    # ── Vitals Comparison ─────────────────────────────────────
    vitals_comparison = get_vitals_comparison(latest)

    return jsonify({
        "total":              total,
        "latest":             {
            **latest,
            "ecg_condition":     ecg_analysis_raw["condition"],
            "ecg_signal_quality": ecg_analysis_raw["signal_quality"],
            "ecg_variance":      ecg_analysis_raw["variance"],
            "ecg_confidence":    ecg_analysis_raw["confidence"],
            "ecg_hr_status":     ecg_analysis_raw["hr_status"],
        },
        "history":            history,
        "full_history":       history,
        "ecg_history":        ecg_history[-50:],
        "ecg_analysis":       ecg_analysis,
        "vitals_comparison":  vitals_comparison,
        "avg_edge_latency":   round(sum(edge_times)  / len(edge_times),  2) if edge_times  else None,
        "avg_cloud_latency":  round(sum(cloud_times) / len(cloud_times), 2) if cloud_times else None,
    })
# ================================================================
#  HEALTH ROUTE  (ESP32 / Simulator) - WITH N8N ALERTS
# ================================================================
@app.route('/health', methods=['POST'])
def receive_health_data():
    global request_count
    request_count += 1
    start_time = time.time()

    data = request.get_json(force=True)

    try:
        temperature = float(data.get("temperature", 0))
        ir_value    = int(data.get("ir_value", 0))
        ecg_value   = int(data.get("ecg_value", 0))
        heart_rate  = int(data.get("heart_rate", 0))
        accel_x     = float(data.get("accel_x", 0.0))
        accel_y     = float(data.get("accel_y", 0.0))
        accel_z     = float(data.get("accel_z", 1.0))
        gyro_x      = float(data.get("gyro_x",  0.0))
        gyro_y      = float(data.get("gyro_y",  0.0))
        gyro_z      = float(data.get("gyro_z",  0.0))
    except Exception as e:
        return jsonify({"error": "Invalid data format"}), 400

    if temperature == -127 or temperature == 85:
        return jsonify({"error": "Invalid temperature reading"}), 400

    # ── Temperature decision ──────────────────────────────────
    if temperature < 35:
        result, decision_type = "Hypothermia", "Edge"
    elif 36.0 <= temperature <= 36.8:
        result, decision_type = "Healthy", "Edge"
    elif temperature > 38:
        result, decision_type = "Fever", "Edge"
    else:
        result        = model.predict([[temperature]])[0]
        decision_type = "Cloud"

    # ── ECG & Motion classification ───────────────────────────
    ecg_status = classify_ecg(ecg_value)
    activity   = classify_activity(accel_x, accel_y, accel_z)

    # ── Advanced ECG analysis (uses rolling buffer) ───────────
    ecg_history.append(ecg_value)
    if len(ecg_history) > 50: ecg_history.pop(0)

    ecg_adv    = analyze_ecg_advanced(ecg_value, heart_rate, ecg_history)
    ecg_condition = ecg_adv["condition"]

    processing_time = round((time.time() - start_time) * 1000, 2)

    print(f"\n{'─'*45}", flush=True)
    print(f"Req #{request_count}", flush=True)
    print(f"  Temp       : {temperature}°C  →  {result} ({decision_type})", flush=True)
    print(f"  ECG        : {ecg_value}  |  HR: {heart_rate} BPM  →  {ecg_condition} [{ecg_adv['signal_quality']} | {ecg_adv['confidence']}% conf]", flush=True)
    print(f"  Accel      : X={accel_x} Y={accel_y} Z={accel_z}  →  {activity}", flush=True)
    print(f"  Time       : {processing_time} ms", flush=True)
    if ecg_adv['findings']:
        print(f"  ECG Findings: {'; '.join(ecg_adv['findings'][:2])}", flush=True)

    # ============================================================
    #  SEND ALERTS TO N8N WEBHOOK - CHECK FOR ABNORMALITIES
    # ============================================================
    if N8N_ENABLED:
        # Check for CRITICAL alerts first
        if activity == "Fall Detected":
            send_alert_to_n8n(
                severity="critical",
                title="🚨 FALL DETECTED! 🚨",
                message=f"Patient fall detected! Request #{request_count}. Accel: ({accel_x}, {accel_y}, {accel_z})",
                data={"temperature": temperature, "heart_rate": heart_rate, "activity": activity, "request_no": request_count}
            )
        
        # Check for ECG critical conditions
        elif ecg_condition in ["No Signal", "Flat Line"]:
            send_alert_to_n8n(
                severity="critical",
                title=f"ECG: {ecg_condition}",
                message=f"Critical ECG condition: {ecg_condition}. Signal quality: {ecg_adv['signal_quality']}",
                data={"ecg_value": ecg_value, "heart_rate": heart_rate, "condition": ecg_condition, "confidence": ecg_adv['confidence']}
            )
        
        # Check for high fever
        elif temperature > 39.0:
            send_alert_to_n8n(
                severity="high",
                title="High Fever Alert",
                message=f"Temperature: {temperature}°C ({round((temperature*9/5)+32,1)}°F)",
                data={"temperature": temperature, "heart_rate": heart_rate, "result": result}
            )
        
        # Check for hypothermia
        elif temperature < 34.0:
            send_alert_to_n8n(
                severity="high",
                title="Hypothermia Alert",
                message=f"Temperature: {temperature}°C - dangerously low!",
                data={"temperature": temperature, "result": result}
            )
        
        # Check for severe tachycardia
        elif heart_rate > 130:
            send_alert_to_n8n(
                severity="high",
                title="Severe Tachycardia",
                message=f"Heart rate: {heart_rate} BPM - dangerously high!",
                data={"heart_rate": heart_rate, "temperature": temperature, "ecg_condition": ecg_condition}
            )
        
        # Check for severe bradycardia
        elif heart_rate < 40 and heart_rate > 0:
            send_alert_to_n8n(
                severity="high",
                title="Severe Bradycardia",
                message=f"Heart rate: {heart_rate} BPM - dangerously low!",
                data={"heart_rate": heart_rate, "temperature": temperature}
            )
        
        # Check for moderate fever
        elif temperature > 38.0:
            send_alert_to_n8n(
                severity="warning",
                title="Fever Alert",
                message=f"Temperature: {temperature}°C ({round((temperature*9/5)+32,1)}°F)",
                data={"temperature": temperature, "result": result}
            )
        
        # Check for tachycardia
        elif heart_rate > 100:
            send_alert_to_n8n(
                severity="warning",
                title="Tachycardia",
                message=f"Heart rate: {heart_rate} BPM",
                data={"heart_rate": heart_rate, "ecg_condition": ecg_condition, "temperature": temperature}
            )
        
        # Check for bradycardia
        elif heart_rate < 60 and heart_rate > 0:
            send_alert_to_n8n(
                severity="warning",
                title="Bradycardia",
                message=f"Heart rate: {heart_rate} BPM",
                data={"heart_rate": heart_rate, "temperature": temperature}
            )
        
        # Check for irregular ECG
        elif ecg_condition == "Irregular":
            send_alert_to_n8n(
                severity="warning",
                title="Irregular Heart Rhythm",
                message=f"ECG shows irregular pattern. Confidence: {ecg_adv['confidence']}%",
                data={"ecg_condition": ecg_condition, "confidence": ecg_adv['confidence'], "heart_rate": heart_rate}
            )

    entry = {
        "request_no":        request_count,
        "temperature":       temperature,
        "ir_value":          ir_value,
        "ecg_value":         ecg_value,
        "heart_rate":        heart_rate,
        "ecg_condition":     ecg_condition,
        "ecg_signal_quality": ecg_adv["signal_quality"],
        "ecg_confidence":    ecg_adv["confidence"],
        "ecg_hr_status":     ecg_adv["hr_status"],
        "accel_x":           accel_x,
        "accel_y":           accel_y,
        "accel_z":           accel_z,
        "gyro_x":            gyro_x,
        "gyro_y":            gyro_y,
        "gyro_z":            gyro_z,
        "activity":          activity,
        "ecg_status":        ecg_status,
        "decision_type":     decision_type,
        "result":            result,
        "processing_time_ms": processing_time
    }

    # Store in memory FIRST
    recent_requests.append(entry)
    if len(recent_requests) > 100: recent_requests.pop(0)

    # MongoDB
    try:
        mongo_entry = entry.copy()
        collection.insert_one(mongo_entry)
    except Exception as e:
        print(f"[MongoDB] Insert failed (data safe in memory): {e}", flush=True)

    # CSV
    try:
        with open(log_file, mode="a", newline="") as f:
            csv.writer(f).writerow([
                request_count, temperature, ir_value,
                ecg_value, heart_rate, ecg_condition,
                accel_x, accel_y, accel_z,
                gyro_x, gyro_y, gyro_z,
                activity, ecg_status,
                decision_type, result, processing_time
            ])
    except Exception as e:
        print(f"[CSV] Write failed: {e}", flush=True)

    return jsonify(entry)
# ================================================================
#  DOWNLOAD CSV
# ================================================================
@app.route('/download/csv')
def download_csv():
    if 'username' not in session: return redirect(url_for('login'))
    import io
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Request_No","Temperature","IR_Value",
        "ECG_Value","Heart_Rate","ECG_Condition","ECG_Signal_Quality","ECG_Confidence",
        "Accel_X","Accel_Y","Accel_Z","Gyro_X","Gyro_Y","Gyro_Z",
        "Activity","ECG_Status","Decision_Type","Result","Processing_Time_ms"
    ])
    for r in recent_requests:
        writer.writerow([
            r["request_no"], r["temperature"], r["ir_value"],
            r.get("ecg_value",""), r.get("heart_rate",""),
            r.get("ecg_condition",""), r.get("ecg_signal_quality",""), r.get("ecg_confidence",""),
            r.get("accel_x",""), r.get("accel_y",""), r.get("accel_z",""),
            r.get("gyro_x",""), r.get("gyro_y",""), r.get("gyro_z",""),
            r.get("activity",""), r.get("ecg_status",""),
            r["decision_type"], r["result"], r["processing_time_ms"]
        ])
    output.seek(0)
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    return Response(output.getvalue(), mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=health_report_{timestamp}.csv"})


# ================================================================
#  DOWNLOAD PDF
# ================================================================
@app.route('/download/pdf')
def download_pdf():
    if 'username' not in session: return redirect(url_for('login'))
    user      = USERS[session['username']]
    timestamp = time.strftime("%d %B %Y, %H:%M:%S")
    rows = ""
    for r in recent_requests:
        result_color = {"Hypothermia":"#1a56c4","Healthy":"#1a7a45","Fever":"#c0392b"}.get(r["result"],"#b7770d")
        ecg_c        = r.get("ecg_condition","--")
        ecg_colors   = {"Normal Sinus":"#1a7a45","Tachycardia":"#d35400","Bradycardia":"#1a56c4","Irregular":"#b7770d","No Signal":"#c0392b","Flat Line":"#c0392b"}
        ecg_color    = ecg_colors.get(ecg_c,"#6b7c93")
        act_icon     = {"Still":"⬜","Walking":"🚶","Running":"🏃","Fall Detected":"⚠️"}.get(r.get("activity",""),"❓")
        rows += f"""<tr>
          <td>{r['request_no']}</td>
          <td>{r['temperature']}°C</td>
          <td>{r['ir_value']}</td>
          <td style="color:#1a56c4">{r.get('ecg_value','--')}</td>
          <td style="color:#c0392b;font-weight:600">{r.get('heart_rate','--')} BPM</td>
          <td style="color:{ecg_color};font-weight:600">{ecg_c}</td>
          <td style="color:#6b7c93">{r.get('ecg_signal_quality','--')} / {r.get('ecg_confidence','--')}%</td>
          <td>{act_icon} {r.get('activity','--')}</td>
          <td>{r['decision_type']}</td>
          <td style="color:{result_color};font-weight:600">{r['result']}</td>
          <td>{r['processing_time_ms']} ms</td>
        </tr>"""
    total      = len(recent_requests)
    edge_count = sum(1 for r in recent_requests if r["decision_type"]=="Edge")
    cloud_count= total - edge_count
    tachycardia_count = sum(1 for r in recent_requests if r.get("ecg_condition")=="Tachycardia")
    bradycardia_count = sum(1 for r in recent_requests if r.get("ecg_condition")=="Bradycardia")
    irregular_count   = sum(1 for r in recent_requests if r.get("ecg_condition")=="Irregular")
    fall_count = sum(1 for r in recent_requests if r.get("activity")=="Fall Detected")

    html = f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><title>Health Report</title>
    <style>
      body{{font-family:Arial,sans-serif;padding:40px;color:#1a2332}}
      .header{{display:flex;align-items:center;gap:16px;margin-bottom:8px}}
      .cross{{width:40px;height:40px;background:#1a6fc4;border-radius:8px;position:relative;display:inline-block;flex-shrink:0}}
      .cross::before,.cross::after{{content:'';position:absolute;background:#fff;border-radius:2px;top:50%;left:50%;transform:translate(-50%,-50%)}}
      .cross::before{{width:20px;height:5px}}.cross::after{{width:5px;height:20px}}
      h1{{font-size:20px;margin:0}} h2{{font-size:14px;margin:24px 0 10px;color:#1a2332;border-bottom:2px solid #eef1f6;padding-bottom:6px}}
      .meta{{font-size:12px;color:#6b7c93;margin-bottom:24px;margin-top:4px}}
      .summary{{display:flex;gap:14px;margin-bottom:24px;flex-wrap:wrap}}
      .s-card{{flex:1;min-width:90px;border:1px solid #dde3ec;border-radius:8px;padding:12px;text-align:center}}
      .s-val{{font-size:22px;font-weight:700;color:#1a6fc4}}.s-lbl{{font-size:9px;color:#6b7c93;text-transform:uppercase;letter-spacing:0.5px}}
      table{{width:100%;border-collapse:collapse;font-size:11px}}
      th{{background:#f0f4f8;padding:8px;text-align:left;font-size:9px;text-transform:uppercase;color:#6b7c93;border-bottom:2px solid #dde3ec}}
      td{{padding:6px 8px;border-bottom:1px solid #eef1f6}}
      tr:nth-child(even) td{{background:#fafbfc}}
      .footer{{margin-top:32px;font-size:11px;color:#8a9bb0;text-align:center;border-top:1px solid #dde3ec;padding-top:12px}}
    </style></head><body>
    <div class="header"><div class="cross"></div><div><h1>MEC Health Monitoring Report</h1></div></div>
    <div class="meta">Generated: {timestamp} &nbsp;·&nbsp; By: {user['full_name']} ({user['role']}) &nbsp;·&nbsp; IIITDM Kancheepuram · EC22B1024</div>
    <div class="summary">
      <div class="s-card"><div class="s-val">{total}</div><div class="s-lbl">Requests</div></div>
      <div class="s-card"><div class="s-val" style="color:#1a6fc4">{edge_count}</div><div class="s-lbl">Edge</div></div>
      <div class="s-card"><div class="s-val" style="color:#e67e22">{cloud_count}</div><div class="s-lbl">Cloud</div></div>
      <div class="s-card"><div class="s-val" style="color:#e67e22">{tachycardia_count}</div><div class="s-lbl">Tachycardia</div></div>
      <div class="s-card"><div class="s-val" style="color:#1a56c4">{bradycardia_count}</div><div class="s-lbl">Bradycardia</div></div>
      <div class="s-card"><div class="s-val" style="color:#b7770d">{irregular_count}</div><div class="s-lbl">Irregular ECG</div></div>
      <div class="s-card"><div class="s-val" style="color:#c0392b">{fall_count}</div><div class="s-lbl">Falls</div></div>
    </div>
    <h2>📋 Sensor Readings Log</h2>
    </table>
      <thead><tr><th>#</th><th>Temp</th><th>IR</th><th>ECG</th><th>HR</th><th>ECG Condition</th><th>Signal Quality/Conf</th><th>Activity</th><th>Decision</th><th>Diagnosis</th><th>Time</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>
    <div class="footer">Real-Time Health Monitoring System Using MEC · ECG Analysis + Normal Comparison · March 2026</div>
    <script>window.onload=function(){{window.print();}}</script>
    </body></html>"""
    return html


# ================================================================
#  STATUS ROUTES
# ================================================================
@app.route('/ping')
def ping():
    return jsonify({"status":"ok","requests":len(recent_requests),"ecg_pts":len(ecg_history)})

@app.route('/api/status')
def api_status():
    try:
        mongo_count  = collection.count_documents({})
        mongo_status = "connected"
    except Exception as e:
        mongo_count  = 0
        mongo_status = f"error: {e}"
    return jsonify({
        "memory_requests": len(recent_requests),
        "mongodb_status":  mongo_status,
        "mongodb_count":   mongo_count,
        "ecg_history_pts": len(ecg_history),
        "latest_result":   recent_requests[-1].get("result") if recent_requests else None,
        "latest_ecg_cond": recent_requests[-1].get("ecg_condition") if recent_requests else None,
    })

# ================================================================
#  RUN
# ================================================================
if __name__ == "__main__":
    print("=" * 60)
    print("🏥 MEC Health Monitor with n8n Integration")
    print("=" * 60)
    print(f"📊 Dashboard: http://127.0.0.1:5000")
    print(f"🔗 n8n Webhook URL: {N8N_WEBHOOK_URL}")
    print(f"📡 n8n Status: {'ENABLED' if N8N_ENABLED else 'DISABLED'}")
    print("=" * 60)
    print("⚠️  IMPORTANT: To receive alerts in n8n:")
    print("   1. Open n8n at http://localhost:5678")
    print("   2. Create a workflow with a Webhook node")
    print("   3. Set HTTP Method: POST, Path: health-alert")
    print("   4. Activate the workflow")
    print("   5. Copy the Production URL and update N8N_WEBHOOK_URL above")
    print("=" * 60)
    app.run(host="0.0.0.0", port=5000, threaded=True)