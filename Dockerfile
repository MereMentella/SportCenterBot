FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# service_account.json is never committed (see .gitignore). It's injected at
# boot from the SERVICE_ACCOUNT_JSON_B64 secret (base64 of the real file) —
# decode it to disk before the bot starts, then hand off to it.
CMD sh -c 'if [ -n "$SERVICE_ACCOUNT_JSON_B64" ]; then echo "$SERVICE_ACCOUNT_JSON_B64" | base64 -d > service_account.json; fi; exec python3 dumb_bot/rule_bot.py'
