FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app

EXPOSE 8101
# 0.0.0.0: inside a container 127.0.0.1 is reachable only from the container itself.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8101"]
