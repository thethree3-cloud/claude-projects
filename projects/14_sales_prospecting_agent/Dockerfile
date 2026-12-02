# Sales prospecting dashboard: the public demo (Project 14, Slice 3).
#   docker build -t sales-prospecting-demo .
#   docker run --rm -p 8514:8501 sales-prospecting-demo   # then open http://localhost:8514
#
# Demo mode is on: the dashboard reads only the committed fictional files in demo/.
# The image holds no pipeline code, no API key and no HubSpot client; none is needed.
FROM python:3.12-slim
# Links the image on GitHub Container Registry to this repository.
LABEL org.opencontainers.image.source="https://github.com/thethree3-cloud/claude-projects" \
      org.opencontainers.image.description="Sales prospecting dashboard public demo (fictional data, read-only)"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PROSPECTING_DEMO=1 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

WORKDIR /app
COPY requirements-dashboard.txt .
RUN pip install -r requirements-dashboard.txt

# .dockerignore lets in only the app, its theme and the three demo files.
COPY . .

# The app user can read the files but not change them; Streamlit only writes to its home.
RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4)"

# No file watching: a deployed app never reloads its own code.
CMD ["streamlit", "run", "streamlit_app.py", "--server.port=8501", "--server.address=0.0.0.0", \
     "--server.headless=true", "--server.fileWatcherType=none"]
