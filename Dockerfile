FROM python:3.12-slim

RUN addgroup --gid 10001 testgen && adduser --disabled-password --gecos '' --uid 10001 --gid 10001 testgen
RUN pip install --no-cache-dir pytest==8.4.2 coverage==7.16.0 hypothesis==6.151.3
WORKDIR /workspace
USER testgen
