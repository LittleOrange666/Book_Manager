FROM python:3.12-alpine

WORKDIR /app

COPY requirements.txt /app/

RUN pip3 install -r requirements.txt

COPY main.py worker.py /app/

COPY templates /app/templates

COPY static /app/static

COPY modules /app/modules

COPY migrations /app/migrations

CMD ["python3", "main.py"]