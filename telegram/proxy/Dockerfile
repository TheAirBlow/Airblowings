FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && useradd --uid 10001 --no-create-home botapi \
 && install -d -m 700 -o botapi -g botapi /data
COPY --chmod=644 proxy.py .
USER botapi
ENV PYTHONUNBUFFERED=1
CMD ["python", "/app/proxy.py"]
