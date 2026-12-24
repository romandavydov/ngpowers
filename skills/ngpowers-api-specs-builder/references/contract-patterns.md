# API Contract Patterns Reference

Read this file only when authoring a new schema from scratch, configuring `buf.yaml` v2, modeling RFC 9457 / OpenAPI 3.2 streaming, or resolving Protobuf wire vs ProtoJSON compatibility edge cases.

## 1. OpenAPI 3.1 / 3.2 Starter Pattern

```yaml
openapi: 3.1.0
info:
  title: Orders API
  version: 1.0.0
security:
  - BearerAuth: []
paths:
  /api/v1/orders:
    get:
      summary: List orders for the authenticated caller
      parameters:
        - name: limit
          in: query
          description: Maximum items per page
          schema:
            type: integer
            minimum: 1
            maximum: 100
            default: 20
      responses:
        "200":
          description: Paginated order list
        "401":
          $ref: "#/components/responses/ProblemUnauthorized"
    post:
      summary: Create an order
      parameters:
        - name: Idempotency-Key
          in: header
          required: true
          description: Client-generated UUID preventing duplicate mutations
          schema:
            type: string
            format: uuid
      requestBody:
        required: true
        content:
          application/json:
            schema:
              $ref: "#/components/schemas/CreateOrderRequest"
      responses:
        "201":
          description: Created order
        "422":
          $ref: "#/components/responses/ProblemUnprocessable"
  /api/v1/orders/{orderId}:
    get:
      summary: Fetch one order by ID
      parameters:
        - name: orderId
          in: path
          required: true
          description: Non-predictable order identifier
          schema:
            type: string
            format: uuid
      responses:
        "200":
          description: Order payload
        "404":
          $ref: "#/components/responses/ProblemNotFound"
components:
  securitySchemes:
    BearerAuth:
      type: http
      scheme: bearer
      bearerFormat: JWT
  schemas:
    CreateOrderRequest:
      type: object
      additionalProperties: false
      required: [customerId, currency]
      properties:
        customerId:
          type: string
          format: uuid
          description: Owner identifier verified against caller context
        currency:
          type: string
          minLength: 3
          maxLength: 3
          description: ISO 4217 currency code
```

**OpenAPI 3.2 notes (when supported by repo toolchain):**
- Use `$self` at root for explicit document base URI.
- Model streaming payloads (`text/event-stream`, `application/jsonl`, `application/json-seq`) with `itemSchema`.
- Prefer native hierarchical tags (`parent`, `summary`, `kind`) over vendor extensions.

## 2. RFC 9457 Problem Details & Deprecation Headers

Return `Content-Type: application/problem+json` for 4xx/5xx HTTP errors:

```json
{
  "type": "/problems/validation-failed",
  "title": "Unprocessable Content",
  "status": 422,
  "detail": "Field 'currency' must be a 3-letter ISO 4217 code.",
  "instance": "/api/v1/orders"
}
```

For deprecated endpoints, emit:
- `Deprecation: @1767225600` (RFC 9745 timestamp)
- `Sunset: Wed, 01 Jul 2026 00:00:00 GMT` (RFC 8594 HTTP-date)
- `Link: </api/v2/orders>; rel="successor-version"`

## 3. Protobuf (`proto3` / Editions) & `buf.yaml` v2

Match the repository's existing `syntax = "proto3";` or `edition = "2023"|"2024"|"2026";`:

```protobuf
syntax = "proto3";

package acme.orders.v1;

message Order {
  reserved 4;
  reserved "legacy_status";

  string order_id = 1;
  string customer_id = 2;
  string note = 3 [deprecated = true];
}
```

Minimal workspace-level `buf.yaml` (`version: v2`):

```yaml
version: v2
modules:
  - path: proto
lint:
  use:
    - STANDARD
breaking:
  use:
    - FILE
```

## 4. Breaking vs Non-Breaking Quick Matrix

| Change | OpenAPI | Protobuf (Binary Wire) | Protobuf (ProtoJSON) | Protobuf (Source) |
|---|---|---|---|---|
| Add optional field | Non-breaking | Non-breaking | Non-breaking | Non-breaking |
| Add required request field | Breaking | N/A | N/A | Breaking (policy) |
| Remove field without `reserved` | Breaking | Breaking if tag reused | Breaking | Breaking |
| Rename field | Breaking | Non-breaking (same tag) | Breaking | Breaking |
| Change field tag number | N/A | Breaking | Non-breaking | Non-breaking |
| Tighten `maxLength` / `enum` | Breaking (request) | Non-breaking (runtime) | Non-breaking (runtime) | Non-breaking |
| Add enum value | Response: may break strict clients | Non-breaking | Breaking for unknown parsers | Non-breaking |
| Mark `deprecated` + headers | Non-breaking | Non-breaking | Non-breaking | Non-breaking |
