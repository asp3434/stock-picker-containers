FROM python:3.12-slim

RUN apt-get update \
  && apt-get install -y --no-install-recommends cron \
  && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY services/collector/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY src/ /app/src/

COPY services/collector/crontab /etc/cron.d/stock_picker
COPY services/collector/run_collector /usr/local/bin/run_collector
COPY services/collector/run_analyzer /usr/local/bin/run_analyzer
COPY services/collector/run_scorer /usr/local/bin/run_scorer
COPY services/collector/entrypoint.sh /entrypoint.sh

RUN chmod 0644 /etc/cron.d/stock_picker \
 && chmod +x /usr/local/bin/run_collector /usr/local/bin/run_analyzer /usr/local/bin/run_scorer /entrypoint.sh

ENV PYTHONUNBUFFERED=1
ENV TZ=America/Denver

ENTRYPOINT ["/entrypoint.sh"]
