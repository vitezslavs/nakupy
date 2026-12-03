FROM python:3.13-slim
WORKDIR /app
COPY app.py .
COPY CHANGELOG.md LICENSE ./
COPY docs/design/nakupy.css docs/design/fonts.css docs/design/logo.svg docs/design/favicon.svg docs/design/
COPY docs/design/fonts docs/design/fonts
ENV NAKUPY_DATA=/data PYTHONUNBUFFERED=1 FOUNDRY_ENV_FILE=/dev/null
ENV NAKUPY_CODE=/data/code
RUN useradd -u 1000 -m nakupy && mkdir /data && chown nakupy /data
USER nakupy
VOLUME /data
EXPOSE 8098
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8098/health')"
CMD ["python", "/app/app.py", "--boot"]
