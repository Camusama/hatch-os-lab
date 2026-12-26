FROM python:3.12-alpine
WORKDIR /app
RUN pip install --no-cache-dir "psycopg[binary]"
COPY . /app
CMD ["python3", "app.py"]
