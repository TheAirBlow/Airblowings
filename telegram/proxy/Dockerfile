FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && useradd --uid 10001 --no-create-home botapi \
 && install -d -m 700 -o botapi -g botapi /data
COPY --chmod=644 proxy.py .
USER botapi
ENV PYTHONUNBUFFERED=1
CMD ["python", "/app/proxy.py"]
