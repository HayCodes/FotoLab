# Photo-processing API only. Build from this folder:  docker build -t fotolab-api backend

FROM python:3.12-slim
# System libraries for OpenCV (libGL, glib) and mediapipe (EGL, GLES).
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libegl1 libgles2 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Bake the background-removal models into the image: no ~200 MB download on cold start.
ENV U2NET_HOME=/models
RUN python -c "from rembg import new_session; [new_session(m) for m in ('isnet-general-use','u2net_human_seg','u2netp')]"
COPY . .
# The face model ships in git, but the Hugging Face copy leaves binaries out:
# fetch Google's identical file then, and check it either way.
RUN test -f models/face_landmarker.task || python -c "import urllib.request as u; u.urlretrieve('https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task','models/face_landmarker.task')" \
    && echo "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff  models/face_landmarker.task" | sha256sum -c -
ENV PYTHONUNBUFFERED=1 HOME=/tmp
# Without the face model the app silently loses skin cleanup and head levelling
# and miscounts faces, so an image where it cannot load must not be built.
RUN python -c "import engine; engine._landmarker()"
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8080\")}/api/health')"
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]
