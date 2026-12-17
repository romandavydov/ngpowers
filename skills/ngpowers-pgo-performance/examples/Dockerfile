FROM golang:1.23-bookworm AS builder
WORKDIR /app

# Dependency resolution
COPY go.mod go.sum ./
RUN go mod download

# Copy source code and the PGO profile
COPY . .

# Build statically using the collected PGO profile (Go 1.21+ uses default.pgo automatically)
RUN CGO_ENABLED=0 GOOS=linux go build -pgo=./default.pgo -trimpath -o /app/myapp .

FROM gcr.io/distroless/static-debian12:nonroot
WORKDIR /app
USER nonroot:nonroot
COPY --from=builder /app/myapp /app/myapp
ENTRYPOINT ["/app/myapp"]
