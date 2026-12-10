# One image for the simulated plant, the Gate and the console; docker-compose.yml picks the command.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --root-user-action=ignore -r requirements.txt

COPY config ./config
COPY gate ./gate
COPY plant ./plant
COPY console ./console
COPY agents ./agents

# compose runs as the host user so files in the bind-mounted data/ stay yours
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin gate && mkdir -p /app/data && chown gate /app/data
USER gate
