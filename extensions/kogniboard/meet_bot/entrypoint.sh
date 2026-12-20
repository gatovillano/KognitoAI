#!/usr/bin/env bash
set -euo pipefail

# 1. Virtual display for Chromium (Google Meet works reliably with Xvfb)
export DISPLAY=:99
rm -f /tmp/.X99-lock /tmp/.X11-unix/X99
Xvfb :99 -screen 0 1280x720x24 -nolisten tcp &
sleep 1

# 1b. Window manager + noVNC local (:6080) para iniciar sesión en Google una sola vez
fluxbox >/dev/null 2>&1 &
x11vnc -display :99 -rfbport 5900 -listen 127.0.0.1 -nopw -forever -shared -quiet >/dev/null 2>&1 &
websockify --web=/usr/share/novnc/ 127.0.0.1:6080 127.0.0.1:5900 >/dev/null 2>&1 &

# 2. PulseAudio virtual speaker + virtual microphone routing
export XDG_RUNTIME_DIR=/tmp/runtime-root
rm -rf "$XDG_RUNTIME_DIR/pulse" /root/.config/pulse
mkdir -p "$XDG_RUNTIME_DIR"
chmod 700 "$XDG_RUNTIME_DIR"

pulseaudio -D --exit-idle-time=-1 --disallow-exit --disable-shm=yes --fail=false || true
for _ in $(seq 1 10); do
  if pactl info >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done

# Sink donde Chromium reproduce el audio entrante de Google Meet (lo capturamos desde meet_speaker.monitor)
pactl load-module module-null-sink sink_name=meet_speaker sink_properties=device.description=MeetSpeaker >/dev/null

# Sink donde inyectamos el TTS de los agentes, expuesto como micrófono virtual meet_mic para Chromium
pactl load-module module-null-sink sink_name=meet_mic_sink sink_properties=device.description=MeetMicSink >/dev/null
pactl load-module module-remap-source master=meet_mic_sink.monitor source_name=meet_mic source_properties=device.description=KogniBoardVirtualMic >/dev/null

pactl set-default-sink meet_speaker
pactl set-default-source meet_mic

export PULSE_SINK=meet_speaker
export PULSE_SOURCE=meet_mic

PORT="${MEET_BOT_PORT:-8018}"
echo "[kogniboard-meet-bot] Audio virtual listo (sink=meet_speaker, source=meet_mic). Iniciando servidor en :${PORT}..."
exec uvicorn server:app --host 0.0.0.0 --port "${PORT}"
