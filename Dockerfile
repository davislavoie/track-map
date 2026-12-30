FROM python:3.12-slim
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*   # rasterio needs it
# GDAL_CACHEMAX: GDAL would keep up to 5% of the machine's memory in raster blocks; MALLOC_ARENA_MAX: fewer half-empty malloc arenas
# for the tile threads (about 450 MB less, measured). See app/main.py.
ENV PYTHONUNBUFFERED=1 CACHE_DIR=/data/cache GDAL_CACHEMAX=256 MALLOC_ARENA_MAX=2
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static
RUN useradd -r -u 1000 app && mkdir -p /data/cache && chown -R app /data
USER app
EXPOSE 8090
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/api/status', timeout=4)"
# keep-alive 75 s (uvicorn's default is 5): a client reusing a connection the server had just closed got "server disconnected" about
# 1 in 1,500 times under load (29 Dec load test: 6 per run at 5 s, none at 75). Longer than a proxy's idle timeout (nginx 60 s), as a proxy wants.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090", "--proxy-headers", "--timeout-keep-alive", "75"]
