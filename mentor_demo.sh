#!/usr/bin/env bash
set -u

stop_audio() {
    kill -TERM "${REC_PID:-}" "${SPK_PID:-}" 2>/dev/null || true
    wait "${REC_PID:-}" "${SPK_PID:-}" 2>/dev/null || true
}
trap 'stop_audio; exit 1' INT TERM

echo "=== 1. Refreshing AEC settings ==="
~/usb_4_mic_array/init_aec.sh

echo ""
echo "=== 2. Live Recording (Stay silent 4s, then speak) ==="
speaker-test -D plughw:CARD=ArrayUAC10,DEV=0 -c 1 -t wav -l 0 >/dev/null 2>&1 &
SPK_PID=$!
arecord -q -D hw:CARD=ArrayUAC10,DEV=0 -c 6 -r 16000 -f S16_LE ~/demo_6ch.wav &
REC_PID=$!

read -n 1 -s -r -p "Recording... Press ANY key to stop: "
echo ""
stop_audio

echo ""
echo "=== 3. Splitting BEFORE (Raw Ch1) and AFTER (AEC Ch0) ==="
python3 - << 'PYEOF'
import os, wave, numpy as np
h = os.path.expanduser("~")
with wave.open(f"{h}/demo_6ch.wav", "rb") as w:
    raw = w.readframes(w.getnframes())
d = np.frombuffer(raw[:(len(raw) // 12) * 12], dtype=np.int16).reshape(-1, 6)
for f, ch in [("demo_raw_ch1.wav", 1), ("demo_aec_ch0.wav", 0)]:
    with wave.open(f"{h}/{f}", "wb") as o:
        o.setnchannels(1)
        o.setsampwidth(2)
        o.setframerate(16000)
        o.writeframes(d[:, ch].tobytes())
print(f"Saved {len(d)/16000:.1f}s -> demo_raw_ch1.wav (BEFORE) and demo_aec_ch0.wav (AFTER)")
PYEOF

echo ""
read -n 1 -s -r -p "Press ANY key to play BEFORE (Raw Mic with echo)..."
echo ""
aplay -D plughw:CARD=ArrayUAC10,DEV=0 ~/demo_raw_ch1.wav

echo ""
read -n 1 -s -r -p "Press ANY key to play AFTER (AEC Echo-Cancelled)..."
echo ""
aplay -D plughw:CARD=ArrayUAC10,DEV=0 ~/demo_aec_ch0.wav
