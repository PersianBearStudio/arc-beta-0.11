# A.R.C relay — self-hosted OpenAI-compatible proxy that keeps the real key server-side.
#
#   docker build -t arc-relay relay/
#   docker run -d --name arc-relay --restart unless-stopped -p 8787:8787 \
#     -e NVIDIA_API_KEY=nvapi-... -e ARC_CLIENT_TOKEN=arc_pub_... arc-relay
#
# Put it behind HTTPS (Caddy, nginx, Cloudflare Tunnel, …) before exposing it.
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py .
ENV ARC_PORT=8787
EXPOSE 8787
CMD ["sh", "-c", "uvicorn server:app --host 0.0.0.0 --port ${ARC_PORT:-8787}"]
