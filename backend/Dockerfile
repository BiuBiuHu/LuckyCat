FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    TZ=Asia/Shanghai

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY src /app/src
COPY backend/app /app/backend/app
COPY configs /app/configs
COPY docs /app/docs
RUN mkdir -p /app/internal/quotes /app/internal/ui /app/data /app/logs \
    && if [ ! -f /app/configs/portfolio.yaml ]; then \
         cp /app/configs/portfolio.example.yaml /app/configs/portfolio.yaml; \
       fi

WORKDIR /app/backend
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
