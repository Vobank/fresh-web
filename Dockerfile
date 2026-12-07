# fresh-web as a container (used by MCP directories such as Glama to start the server and list its tools).
# Pure standard library: nothing to install. Talks MCP over stdio: docker run -i --rm <image>
FROM python:3.12-slim
WORKDIR /app
COPY fresh_web ./fresh_web
RUN useradd --create-home app
USER app
ENV PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["python", "-m", "fresh_web"]
