FROM python:3.12.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY edge_watch.py social_leads.py ./
USER 10001:10001
ENTRYPOINT ["python3", "/app/edge_watch.py"]
