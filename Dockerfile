# Ready for Hugging Face Spaces (Free Docker SDK: 2 vCPU, 16 GB RAM) or any Docker host
FROM python:3.11-slim

WORKDIR /app

# Lightweight runtime libraries for OpenCV
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Hugging Face Spaces expects port 7860 by default; Render/Railway inject $PORT
ENV PORT=7860
EXPOSE 7860

CMD ["sh", "-c", "gunicorn app:app --bind 0.0.0.0:${PORT} --workers 1 --threads 4 --timeout 120"]
