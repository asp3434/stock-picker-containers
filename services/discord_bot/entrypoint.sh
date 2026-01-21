#!/bin/sh
set -e

mkdir -p /data/logs

# Install crontab file
crontab /etc/cron.d/discord_bot

# Run cron in the foreground so the container stays alive
cron -f
