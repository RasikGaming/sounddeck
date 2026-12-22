FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg curl unzip ca-certificates && rm -rf /var/lib/apt/lists/*
RUN ARCH=$(dpkg --print-architecture) && \
    if [ "$ARCH" = "arm64" ]; then DA="aarch64"; else DA="x86_64"; fi && \
    curl -4fsSL --connect-timeout 15 --max-time 60 --retry 2 "https://github.com/denoland/deno/releases/latest/download/deno-${DA}-unknown-linux-gnu.zip" -o /tmp/d.zip && \
    unzip -q /tmp/d.zip -d /usr/local/bin && chmod +x /usr/local/bin/deno && rm -f /tmp/d.zip
RUN useradd -m -u 1000 sounddeck
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=sounddeck:sounddeck . .
RUN mkdir -p /app/assets /app/logs /app/audio_vault && chown -R sounddeck:sounddeck /app && \
    su -s /bin/sh sounddeck -c 'python scripts/generate_assets.py --color "#00E5FF" --theme sounddeck || true'
USER sounddeck
CMD ["python", "main.py"]
