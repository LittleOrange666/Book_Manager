FROM python:3.12-alpine

WORKDIR /app

COPY requirements.txt /app/

RUN pip3 install -r requirements.txt

COPY main.py worker.py /app/

COPY templates /app/templates

COPY static /app/static

COPY modules /app/modules

COPY migrations /app/migrations

# Run as the same uid as qBittorrent's PUID, so book files both write stay owned by one user. The home dir
# is needed for gunicorn's control socket (~/.gunicorn); /app stays root-owned and read-only to the app.
RUN adduser -D -u 1000 app
USER app

CMD ["python3", "main.py"]