FROM python:3.12-slim

# mediapipe pulls in full OpenCV, which needs these system libraries.
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Bake the background-removal models into the image so the first photo is not
# slowed by a ~200 MB download (and restarts never re-download them).
ENV U2NET_HOME=/models
RUN python -c "from rembg import new_session; [new_session(m) for m in ('isnet-general-use','u2net_human_seg','u2netp')]"

COPY . .
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
