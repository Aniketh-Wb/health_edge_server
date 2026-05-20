"""
ESP32 Sensor Simulator — Updated with AD8232 ECG + MPU6050
===========================================================
Simulates the ESP32 sending data from all 4 sensors:

  ✅ DS18B20       — Body temperature (°C)
  ✅ MAX30102      — IR / pulse oximeter (raw ADC)
  ✅ AD8232        — ECG (raw ADC 0–4095, 12-bit ESP32 ADC)
  ✅ MPU6050       — Accelerometer (g) + Gyroscope (°/s)

HOW TO RUN:
-----------
Step 1: pip install requests
Step 2: python app.py         (in terminal 1)
Step 3: python esp32_simulator.py  (in terminal 2)
"""

import requests
import random
import time
import math

# ─────────────────────────────────────────────
#  CONFIGURATION
# ─────────────────────────────────────────────
EDGE_SERVER_IP   = "127.0.0.1"
EDGE_SERVER_PORT = 5000
ENDPOINT         = f"http://{EDGE_SERVER_IP}:{EDGE_SERVER_PORT}/health"

POLLING_INTERVAL = 2      # seconds
TOTAL_REQUESTS   = 0      # 0 = infinite


# ─────────────────────────────────────────────
#  DS18B20 — Temperature Generator
# ─────────────────────────────────────────────
def generate_temperature():
    region = random.choices(
        ["hypothermia", "uncertain", "healthy", "fever"],
        weights=[20, 25, 30, 25]
    )[0]
    if region == "hypothermia":
        return round(random.uniform(28.0, 34.9), 2)
    elif region == "uncertain":
        if random.random() < 0.5:
            return round(random.uniform(35.0, 35.9), 2)
        else:
            return round(random.uniform(36.9, 38.0), 2)
    elif region == "healthy":
        return round(random.uniform(36.0, 36.8), 2)
    else:
        return round(random.uniform(38.1, 42.0), 2)


# ─────────────────────────────────────────────
#  MAX30102 — IR Value Generator
# ─────────────────────────────────────────────
def generate_ir_value():
    return random.randint(500, 90000)


# ─────────────────────────────────────────────
#  AD8232 — ECG Waveform Generator
#
#  Simulates a realistic PQRST cardiac cycle.
#  ESP32 12-bit ADC maps the analog output to 0–4095.
#  At rest the baseline hovers around 2048 (mid-rail).
#  Each call returns ONE sample from a continuous cycle.
# ─────────────────────────────────────────────
_ecg_sample_index = 0
_ecg_cycle_len    = 25    # one heartbeat = 25 simulator ticks (~50s at 2s interval)
                           # (real ECG needs 250+ sps; this is for display trend only)

def generate_ecg_sample():
    global _ecg_sample_index
    pos = (_ecg_sample_index % _ecg_cycle_len) / _ecg_cycle_len   # 0.0 – 1.0

    val = 2048   # baseline (mid-rail)

    # P wave  — small positive bump at 10–20% of cycle
    if 0.10 < pos < 0.20:
        val += int(150 * math.sin(math.pi * (pos - 0.10) / 0.10))

    # Q wave  — small dip just before QRS
    elif 0.28 < pos < 0.32:
        val -= int(100 * math.sin(math.pi * (pos - 0.28) / 0.04))

    # R wave  — large spike (the tall peak of QRS)
    elif 0.32 < pos < 0.38:
        val += int(900 * math.sin(math.pi * (pos - 0.32) / 0.06))

    # S wave  — dip after R
    elif 0.38 < pos < 0.42:
        val -= int(180 * math.sin(math.pi * (pos - 0.38) / 0.04))

    # T wave  — medium positive bump at 50–65%
    elif 0.50 < pos < 0.65:
        val += int(280 * math.sin(math.pi * (pos - 0.50) / 0.15))

    # Add ADC noise
    val += random.randint(-25, 25)
    _ecg_sample_index += 1
    return max(0, min(4095, val))


# ─────────────────────────────────────────────
#  AD8232 — Heart Rate Generator
#  Real firmware would detect R-R intervals.
#  Here we derive BPM from the simulated cycle.
# ─────────────────────────────────────────────
def generate_heart_rate():
    # Realistic resting range with slight noise
    base_bpm = 72
    return base_bpm + random.randint(-12, 18)   # 60–90 BPM range


# ─────────────────────────────────────────────
#  MPU6050 — Accelerometer Generator  (g-force)
#
#  States: Still | Walking | Running | Fall
#  At rest, Z ≈ 1g (gravity), X/Y ≈ 0g.
# ─────────────────────────────────────────────
def generate_accel():
    state = random.choices(
        ["still", "walking", "running", "fall"],
        weights=[40, 35, 20, 5]
    )[0]

    if state == "still":
        ax = round(random.uniform(-0.05, 0.05),  3)
        ay = round(random.uniform(-0.05, 0.05),  3)
        az = round(random.uniform(0.95,  1.05),  3)

    elif state == "walking":
        ax = round(random.uniform(-0.30, 0.30),  3)
        ay = round(random.uniform(-0.25, 0.25),  3)
        az = round(random.uniform(0.85,  1.30),  3)

    elif state == "running":
        ax = round(random.uniform(-0.80, 0.80),  3)
        ay = round(random.uniform(-0.70, 0.70),  3)
        az = round(random.uniform(0.60,  1.80),  3)

    else:  # fall
        ax = round(random.uniform(-2.0,  2.0),   3)
        ay = round(random.uniform(-2.0,  2.0),   3)
        az = round(random.uniform(-1.5,  3.5),   3)

    return ax, ay, az, state


# ─────────────────────────────────────────────
#  MPU6050 — Gyroscope Generator  (°/s)
#
#  Matches the movement state from accelerometer.
# ─────────────────────────────────────────────
def generate_gyro(motion_state):
    ranges = {
        "still":   0.5,
        "walking": 30.0,
        "running": 80.0,
        "fall":    180.0
    }
    r = ranges.get(motion_state, 5.0)
    gx = round(random.uniform(-r, r), 2)
    gy = round(random.uniform(-r, r), 2)
    gz = round(random.uniform(-r, r), 2)
    return gx, gy, gz


# ─────────────────────────────────────────────
#  DISPLAY HELPERS
# ─────────────────────────────────────────────
def format_diagnosis(result):
    return {"Hypothermia":"🔵 Hypothermia","Healthy":"🟢 Healthy","Fever":"🔴 Fever"}.get(result, f"🟡 {result}")

def format_activity(state):
    return {"still":"⬜ Still","walking":"🚶 Walking","running":"🏃 Running","fall":"🆘 Fall Detected"}.get(state, f"❓ {state}")

def format_ecg_status(ecg_val):
    if ecg_val < 100 or ecg_val > 4000: return "📵 No Signal"
    elif 1200 <= ecg_val <= 3200:        return "💚 Normal Sinus"
    else:                                 return "🟡 Irregular"


# ─────────────────────────────────────────────
#  MAIN SIMULATOR LOOP
# ─────────────────────────────────────────────
def run_simulator():
    print("=" * 60)
    print("   ESP32 Sensor Simulator — MEC Health Monitor")
    print("   Sensors: DS18B20 | MAX30102 | AD8232 | MPU6050")
    print("=" * 60)
    print(f"  Endpoint : {ENDPOINT}")
    print(f"  Interval : {POLLING_INTERVAL}s")
    print(f"  Requests : {'Infinite' if TOTAL_REQUESTS == 0 else TOTAL_REQUESTS}")
    print("=" * 60)
    print()

    req_no = 1

    while True:

        # ── Generate all sensor readings ──────────────────────
        temperature          = generate_temperature()
        ir_value             = generate_ir_value()
        ecg_value            = generate_ecg_sample()
        heart_rate           = generate_heart_rate()
        accel_x, accel_y, accel_z, motion_state = generate_accel()
        gyro_x,  gyro_y,  gyro_z               = generate_gyro(motion_state)

        # ── Package payload ───────────────────────────────────
        payload = {
            # DS18B20
            "temperature": temperature,
            # MAX30102
            "ir_value":    ir_value,
            # AD8232
            "ecg_value":   ecg_value,
            "heart_rate":  heart_rate,
            # MPU6050
            "accel_x":     accel_x,
            "accel_y":     accel_y,
            "accel_z":     accel_z,
            "gyro_x":      gyro_x,
            "gyro_y":      gyro_y,
            "gyro_z":      gyro_z
        }

        temp_f = round((temperature * 9/5) + 32, 2)
        accel_mag = round(math.sqrt(accel_x**2 + accel_y**2 + accel_z**2), 3)

        print(f"REQUEST #{req_no}")
        print(f"  🌡️  DS18B20   → {temperature}°C  ({temp_f}°F)")
        print(f"  ❤️  MAX30102  → IR: {ir_value:,}")
        print(f"  📈 AD8232    → ECG: {ecg_value}  |  HR: {heart_rate} BPM  |  {format_ecg_status(ecg_value)}")
        print(f"  📐 MPU6050   → Accel [{accel_x:+.3f}, {accel_y:+.3f}, {accel_z:+.3f}]g  |  Mag: {accel_mag}g  |  {format_activity(motion_state)}")
        print(f"               → Gyro  [{gyro_x:+.2f}, {gyro_y:+.2f}, {gyro_z:+.2f}] °/s")

        try:
            response = requests.post(ENDPOINT, json=payload, timeout=5)

            if response.status_code == 200:
                d = response.json()
                print(f"  ✅ Server    → {format_diagnosis(d.get('result','?'))}")
                print(f"               → Decision: {d.get('decision_type','?')}  |  Activity: {d.get('activity','?')}  |  ECG: {d.get('ecg_status','?')}")
                print(f"               → Time: {d.get('processing_time_ms','?')} ms  |  Req#: {d.get('request_no','?')}")
            else:
                print(f"  ⚠️  Server error {response.status_code}: {response.text}")

        except requests.exceptions.ConnectionError:
            print("  ❌ Cannot connect — is Flask running?")
        except requests.exceptions.Timeout:
            print("  ❌ Request timed out (5s)")
        except Exception as e:
            print(f"  ❌ Error: {e}")

        print("─" * 60)

        if TOTAL_REQUESTS > 0 and req_no >= TOTAL_REQUESTS:
            print(f"\n✅ Done — {TOTAL_REQUESTS} requests sent.")
            print("   Check health_log.csv for all logged results.")
            break

        req_no += 1
        time.sleep(POLLING_INTERVAL)


# ─────────────────────────────────────────────
#  ENTRY POINT
# ─────────────────────────────────────────────
if __name__ == "__main__":
    try:
        run_simulator()
    except KeyboardInterrupt:
        print("\n\n⛔ Simulator stopped (Ctrl+C)")
        print("   Check health_log.csv for results so far.")