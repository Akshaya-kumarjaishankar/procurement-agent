# Stage 1: download the data and build the table. This stage is thrown away afterwards.
FROM python:3.12-slim AS data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY procurement/__init__.py procurement/download_data.py procurement/build_table.py procurement/
RUN python -m procurement.download_data && python -m procurement.build_table

# Stage 2: the app itself, with only what it needs to run.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY procurement/ procurement/
COPY --from=data /app/data/procurement.duckdb data/procurement.duckdb
RUN useradd --create-home appuser && mkdir logs && chown appuser logs
USER appuser
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "procurement.api:app", "--host", "0.0.0.0", "--port", "8000"]
