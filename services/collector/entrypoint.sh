#!/bin/sh
set -eu

crontab /etc/cron.d/stock_picker
exec cron -f
