FROM mcr.microsoft.com/playwright/python:v1.49.0-noble

ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    pulseaudio \
    pulseaudio-utils \
    ffmpeg \
    xvfb \
    fluxbox \
    x11vnc \
    novnc \
    websockify \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --ignore-installed typing-extensions -r requirements.txt

COPY server.py entrypoint.sh ./
RUN chmod +x /app/entrypoint.sh && mkdir -p /data/chrome_profile

EXPOSE 8018

ENTRYPOINT ["/app/entrypoint.sh"]
