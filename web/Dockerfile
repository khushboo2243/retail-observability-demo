FROM python:3.11-slim
WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --upgrade pip \
 && pip install --no-cache-dir -r requirements.txt

COPY . .
EXPOSE 8080

# Correlate logs with traces automatically
ENV OTEL_PYTHON_LOG_CORRELATION=true
# Default API discovery (overridable via manifest)
ENV API_BASE=http://api.demo-obs.svc.cluster.local:8080

# Threads let a worker serve other requests while a browser holds a connection
# open, or while /demo/load is calling this same app.
CMD ["gunicorn","-w","2","--threads","8","-b","0.0.0.0:8080","web_app:app","--access-logfile","-"]
