# Text2SQL Agent: Streamlit UI image.  Build:  docker build -t text2sql-agent .
# Default build targets the machine you build on (amd64 on GitHub runners and on x86 EC2 such as t3.small).
# For ARM / Graviton (t4g.*) build with:  docker buildx build --platform linux/arm64 -t text2sql-agent .
FROM python:3.11-slim-bookworm

# lets GHCR link the image to the repo (set with --build-arg REPO_URL=https://github.com/<you>/<repo>)
ARG REPO_URL=""
LABEL org.opencontainers.image.source="${REPO_URL}" \
      org.opencontainers.image.title="text2sql-agent"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv

# dependencies first: this layer is reused until requirements.txt changes
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY streamlit_app.py .

# never run as root
RUN useradd --create-home --uid 10001 appuser && chown -R appuser /srv
USER 10001

EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8501/_stcore/health', timeout=3).status == 200 else 1)"]

CMD ["streamlit", "run", "streamlit_app.py", \
     "--server.address=0.0.0.0", "--server.port=8501", \
     "--server.headless=true", "--browser.gatherUsageStats=false"]
