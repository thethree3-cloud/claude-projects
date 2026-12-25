# Private price server for the book scanner. No keys are in the image; Azure passes them in as secrets.
FROM python:3.12-slim
LABEL org.opencontainers.image.source="https://github.com/thethree3-cloud/claude-projects" \
      org.opencontainers.image.description="Book price lookups for Claude, behind a one-person login"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY app.py auth.py prices.py ./
RUN useradd --create-home --uid 10001 app
USER app
EXPOSE 8000
CMD ["python", "app.py"]
