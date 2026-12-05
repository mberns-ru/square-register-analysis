# The FastAPI backend (main.py). The Streamlit app is deployed separately (Streamlit Community Cloud).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements-api.txt .
RUN pip install -r requirements-api.txt

COPY config.py main.py ./
COPY endpoints ./endpoints
COPY models ./models
COPY services ./services
COPY utils ./utils

RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:' + __import__('os').environ.get('PORT', '8000') + '/health')"
# Hosts such as Render set PORT; settings come from environment variables (see config.py).
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
