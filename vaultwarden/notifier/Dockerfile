FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && useradd --uid 10001 --no-create-home notifier \
 && install -d -o notifier -g notifier /state
COPY --chmod=644 notifier.py .
USER notifier
HEALTHCHECK --interval=60s --start-period=60s CMD ["python", "-c", "import os,sys,time; sys.exit(time.time()-os.path.getmtime('/state/heartbeat') > 600)"]
ENTRYPOINT ["python", "/app/notifier.py"]
