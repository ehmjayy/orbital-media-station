# Cooper Station Buildarr image: pinned plugins baked in so `make buildarr-apply`
# and `make apply` run deterministically without hitting PyPI on every run.
FROM python:3.11-slim

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm -f /tmp/requirements.txt
