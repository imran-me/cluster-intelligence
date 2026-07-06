FROM python:3.11-slim

# Hugging Face Spaces run the container as a non-root user (uid 1000).
# Create it up front so the app can write its SQLite audit/journal at runtime.
RUN useradd -m -u 1000 user

WORKDIR /app

COPY pyproject.toml ./
COPY backend ./backend
COPY frontend ./frontend
COPY train_model.py ./
COPY models ./models
COPY data ./data

RUN pip install --no-cache-dir -e . \
    && mkdir -p /app/data \
    && chown -R user:user /app

USER user

EXPOSE 8000
# default: SIM mode, no external infra required (works on any free host)
ENV EON_ADAPTER=simulator EON_MODE=advisory \
    HOME=/home/user PATH=/home/user/.local/bin:$PATH
CMD ["python", "-m", "uvicorn", "eon.api.server:app", "--host", "0.0.0.0", "--port", "8000"]
