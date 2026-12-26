FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock && pip check

COPY *.py ./

RUN mkdir -p /app/data && python -c "import main, backup_sqlite, health; main.config.validate()"

CMD ["python", "main.py"]
