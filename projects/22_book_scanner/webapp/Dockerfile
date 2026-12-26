# The book scanner web app. Built from projects/22_book_scanner (see the workflow). No keys are in the image.
FROM python:3.12-slim
LABEL org.opencontainers.image.source="https://github.com/thethree3-cloud/claude-projects" \
      org.opencontainers.image.description="Book scanner web app, behind a shared password"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app/webapp
COPY webapp/requirements.txt .
RUN pip install -r requirements.txt
COPY index.html zxing_reader.js /app/
COPY server/prices.py /app/server/
COPY webapp/web.py webapp/watch.py webapp/web.js ./
RUN useradd --create-home --uid 10001 app
USER app
EXPOSE 8000
CMD ["python", "web.py"]
