FROM python:3.11-slim
RUN apt-get update -qq && apt-get install -y -qq git && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir pytest pytest-django pytz asgiref sqlparse
WORKDIR /app
