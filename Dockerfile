FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app
COPY requirements-web.txt .
RUN pip install --no-cache-dir -r requirements-web.txt
COPY main.py manage.py ./
COPY stockweb ./stockweb
RUN useradd -m -u 10001 app && mkdir /data && chown app /data
USER 10001
EXPOSE 8000
# one worker process on purpose: the in-process queue feeds a single Ollama
CMD ["sh", "-c", "python manage.py migrate --noinput && exec gunicorn stockweb.wsgi -b 0.0.0.0:8000 --workers 1 --threads 8 --timeout 300"]
