FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --upgrade pip
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 8080
ENV OTEL_PYTHON_LOG_CORRELATION=true
CMD ["gunicorn","-w","2","-b","0.0.0.0:8080","api_app:app","--access-logfile","-"]
