FROM python:3.12-slim

# Arabic-capable fonts, and look-alikes of Arial, Times New Roman and Calibri, for the PDF renderer
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-noto-core fonts-noto-ui-core fonts-liberation fonts-crosextra-carlito libpango-1.0-0 libpangoft2-1.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY .streamlit ./.streamlit
RUN uv sync --frozen --no-dev --extra html

ENV SECRETARY_SERVER=1 \
    SECRETARY_DATA_DIR=/data \
    PATH="/app/.venv/bin:$PATH"
VOLUME /data
EXPOSE 8501
CMD ["secretary"]