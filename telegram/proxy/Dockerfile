FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && useradd --uid 10001 --no-create-home botapi \
 && install -d -m 700 -o botapi -g botapi /data
COPY --chmod=644 proxy.py .
USER botapi
ENV PYTHONUNBUFFERED=1
CMD ["python", "/app/proxy.py"]
