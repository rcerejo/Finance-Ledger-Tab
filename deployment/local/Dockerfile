FROM python:3.12-slim-bookworm AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/opt/finance HOME=/home/finance
WORKDIR /opt/finance
COPY requirements.txt requirements-analyst.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-analyst.txt
RUN groupadd --gid 10001 finance \
    && useradd --uid 10001 --gid finance --create-home finance \
    && install -d -o finance -g finance -m 0700 /var/lib/finance/vault \
    && chown finance:finance /opt/finance
COPY --chown=finance:finance . .

FROM base AS dbt
RUN pip install --no-cache-dir -r requirements.txt dbt-postgres==1.10.0
USER finance

FROM base AS app
USER finance
