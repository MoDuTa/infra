FROM mcr.microsoft.com/playwright/python:v1.58.0-noble
RUN pip install --no-cache-dir playwright==1.58.0 argon2-cffi==25.1.0 cryptography==46.0.5 'psycopg[binary]==3.3.3'
WORKDIR /test
COPY *.py ./
ENTRYPOINT ["python", "-u"]
