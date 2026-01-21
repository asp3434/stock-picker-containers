FROM python:3.12-slim

RUN apt-get update \
  && apt-get install -y --no-install-recommends cron \
  && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY services/discord_bot/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY services/discord_bot/run_discord_post.py /app/run_discord_post.py
COPY services/discord_bot/crontab /etc/cron.d/discord_bot
COPY services/discord_bot/entrypoint.sh /entrypoint.sh

# wrapper in /usr/local/bin (like your other services)
COPY services/discord_bot/run_discord_post /usr/local/bin/run_discord_post

# optional: if you still want to copy this over unchanged
COPY src/market_hours.py /app/market_hours.py

RUN chmod 0644 /etc/cron.d/discord_bot \
 && chmod +x /usr/local/bin/run_discord_post /entrypoint.sh

ENV PYTHONUNBUFFERED=1
ENV TZ=America/Denver

ENTRYPOINT ["/entrypoint.sh"]
