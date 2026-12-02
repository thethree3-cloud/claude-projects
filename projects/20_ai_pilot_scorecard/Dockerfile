# AI Pilot Scorecard: the public demo (Slice 7).
#   docker build -t ai-pilot-scorecard .
#   docker run --rm -p 8510:8501 ai-pilot-scorecard      # then open http://localhost:8510
#
# Demo mode is on: each visitor gets a private copy of the fictional demo company,
# and the Claude features are off. No API key is in this image, and none is needed.
FROM python:3.12-slim
# Links the image on GitHub Container Registry to this repository.
LABEL org.opencontainers.image.source="https://github.com/thethree3-cloud/claude-projects" \
      org.opencontainers.image.description="AI Pilot Scorecard public demo (fictional data, Claude features off)"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PILOT_SCORECARD_DEMO=1 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

# Only what the app needs (see .dockerignore): code, pages, config, and the one
# recorded eval trace the demo shows on the "New idea" page.
COPY . .

RUN useradd --create-home --uid 10001 app && chown -R app /app
USER app

EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4)"

# No file watching: a deployed app never reloads its own code.
CMD ["streamlit", "run", "streamlit_app.py", "--server.port=8501", "--server.address=0.0.0.0", \
     "--server.headless=true", "--server.fileWatcherType=none"]
