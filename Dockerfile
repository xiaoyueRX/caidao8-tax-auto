FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY caidao_cli.py caidao_web.py tax_codes.json ./
COPY plans ./plans

EXPOSE 8098
CMD ["python3", "caidao_web.py"]
