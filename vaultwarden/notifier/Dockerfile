FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && useradd --uid 10001 --no-create-home notifier \
 && install -d -o notifier -g notifier /state
COPY --chmod=644 notifier.py .
USER notifier
HEALTHCHECK --interval=60s --start-period=60s CMD ["python", "-c", "import os,sys,time; sys.exit(time.time()-os.path.getmtime('/state/heartbeat') > 600)"]
ENTRYPOINT ["python", "/app/notifier.py"]
