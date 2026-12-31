FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && useradd --uid 10001 --no-create-home botapi \
 && install -d -m 700 -o botapi -g botapi /data
COPY --chmod=644 proxy.py .
USER botapi
ENV PYTHONUNBUFFERED=1
CMD ["python", "/app/proxy.py"]
