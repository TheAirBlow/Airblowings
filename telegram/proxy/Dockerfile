FROM python:3.13-slim
RUN pip install --no-cache-dir "kurigram[fast]==2.2.28" "aiohttp>=3.11,<4" \
 && useradd --uid 10001 --no-create-home botapi \
 && install -d -m 700 -o botapi -g botapi /data
WORKDIR /app
COPY --chmod=644 proxy.py /app/proxy.py
USER botapi
ENV PYTHONUNBUFFERED=1
CMD ["python", "/app/proxy.py"]
