FROM golang:1.21 as builder
WORKDIR /app

# Dependency resolution
COPY go.mod go.sum ./
RUN go mod download

# Copy source code and the PGO profile
COPY . .

# Build using the collected PGO profile
# In Go 1.21+, if default.pgo is in the main directory, `-pgo=auto` is the default.
# The explicit flag ensures backwards/cross-version clarity.
RUN go build -pgo=./default.pgo -o myapp .

FROM debian:latest
WORKDIR /root/
RUN apt-get update && apt-get install -y ca-certificates && rm -rf /var/cache/apk/*

COPY --from=builder /app/myapp .
CMD ["./myapp"]
