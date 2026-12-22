FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home --uid 10001 bot
COPY . .
RUN mkdir state && chown -R bot:bot /app
USER bot
ENV BOT_HOST=0.0.0.0 ALLOW_PRIVATE_NETWORK=yes
EXPOSE 8080
CMD ["python","app.py"]
