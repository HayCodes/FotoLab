# One container: the website (static export) and the photo API on the same port.

FROM node:22-slim AS site
WORKDIR /site
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN rm -f .env.local && STATIC_EXPORT=1 npm run build

FROM python:3.12-slim
# mediapipe pulls in full OpenCV, which needs these system libraries.
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Bake the background-removal models into the image: no ~200 MB download on cold start.
ENV U2NET_HOME=/models
RUN python -c "from rembg import new_session; [new_session(m) for m in ('isnet-general-use','u2net_human_seg','u2netp')]"
COPY backend/ ./
# The face model ships in git, but the Hugging Face copy leaves binaries out:
# fetch Google's identical file then, and check it either way.
RUN test -f models/face_landmarker.task || python -c "import urllib.request as u; u.urlretrieve('https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task','models/face_landmarker.task')" \
    && echo "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff  models/face_landmarker.task" | sha256sum -c -
COPY --from=site /site/out ./static
ENV PYTHONUNBUFFERED=1 HOME=/tmp
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]
