FROM python:3.12-slim
WORKDIR /app
COPY agent-search/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir cryptography==46.0.3
COPY agent-search/providers.py agent-search/pages.py agent-admin/admin.py ./
COPY agent-admin/static ./static
USER 1000
CMD ["python","-B","-m","uvicorn","admin:app","--host","0.0.0.0","--port","8000","--no-access-log","--no-proxy-headers","--limit-concurrency","32"]
