FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir "agentring[voice] @ git+https://github.com/mutonby/agentring.git#subdirectory=daemon"

COPY . .

RUN sed -i 's/\r$//' deploy/start_cloud.sh \
    && chmod +x deploy/start_cloud.sh \
    && mkdir -p /app/data /root/.agentring

EXPOSE 8000

CMD ["./deploy/start_cloud.sh"]
