FROM golang:1.26-alpine AS threads-cli-builder
RUN mkdir -p /out && GOBIN=/out go install github.com/tamnd/threads-cli/cmd/th@v0.1.1

FROM python:3.12-slim

WORKDIR /app
COPY --from=threads-cli-builder /out/th /usr/local/bin/th
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY tests ./tests
RUN mkdir -p /app/data

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
