FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && useradd --uid 10001 --no-create-home notifier \
 && install -d -o notifier -g notifier /state
COPY --chmod=644 notifier.py .
USER notifier
HEALTHCHECK --interval=60s --start-period=60s CMD ["python", "-c", "import os,sys,time; sys.exit(time.time()-os.path.getmtime('/state/heartbeat') > 600)"]
ENTRYPOINT ["python", "/app/notifier.py"]
