FROM python:3.12-slim AS runtime
RUN sed -i "s|http://deb.debian.org|https://deb.debian.org|g" /etc/apt/sources.list.d/debian.sources && apt-get update && apt-get install -y --no-install-recommends qemu-system-x86 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
FROM node:22-bookworm-slim AS node
FROM python:3.12-slim AS guest
COPY --from=node /usr/local/bin/node /usr/local/bin/node
RUN /usr/local/bin/node -v && python -V
COPY build_guest.py init.py archive.py /build/
RUN python /build/build_guest.py

FROM runtime
COPY --from=guest /guest.cpio /app/guest.cpio
COPY main.py usage.py vm.py archive.py ./
USER 1000
CMD ["python","-B","-m","uvicorn","main:app","--host","0.0.0.0","--port","8000","--no-access-log","--no-proxy-headers","--limit-concurrency","48"]
