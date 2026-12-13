---
name: ngpowers-api-specs-builder
description: 'Design and validate OpenAPI 3.0 and Protobuf (Buf) schemas for API backward compatibility and contract accuracy. Triggers: openapi, protobuf, buf lint, api contract.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# API Specs Builder

Rules and validation workflow for designing, versioning, and verifying API contracts across Next.js frontends and Go microservices.

## 1. Design Standards

- **RESTful JSON:**
  - URL paths MUST use kebab-case: `/api/v1/user-profiles/`.
  - JSON fields MUST use camelCase: `{"userId": 123, "sessionToken": "abc"}`.
  - Return accurate HTTP status codes (`200 OK`, `201 Created`, `400 Bad Request`, `401 Unauthorized`, `403 Forbidden`, `404 Not Found`, `429 Too Many Requests`, `500 Internal Server Error`).
- **Protobuf & Buf:**
  - Namespace packages as `<company>.<service>.v1`.
  - Field names MUST use snake_case: `string session_token = 1;`.
  - MUST NOT change published Protobuf field tag numbers.

## 2. API Contract Checklist

- [ ] **Authentication:** All protected endpoints require auth headers (JWT Bearer token or session cookies).
- [ ] **Input validation:** Schema fields MUST explicitly define max lengths, types, and formats (e.g., email, UUID).
- [ ] **Backward compatibility & Breaking Changes:**
  - Changes to existing schemas MUST be additive (optional fields only).
  - MUST NOT remove, rename, or change the type of fields within the same API version.
  - Breaking changes MUST introduce a new API version (`v1` -> `v2`) and mark legacy methods `deprecated`.
- [ ] **Standardized error payload:**
  ```json
  {
    "error": "invalid_credentials",
    "message": "Provided email or password is invalid."
  }
  ```

## 3. Automated Contract Validation & Mock Generation

1. **Validate declared OpenAPI/Protobuf schemas against live routes:**
   ```bash
   ngpowers validate-api-contract
   ```
   *(MCP equivalent: `ngpowers_spec(action="validate_api")`.)*
2. **Generate mock response payload for an endpoint:**
   ```bash
   ngpowers validate-api-contract --mock "/api/v1/users"
   ```

## 4. Required Deliverables

Every schema design MUST output:
1. Valid **OpenAPI 3.0 YAML/JSON** specifications.
2. Valid **Proto3 files** passing compilation and `buf lint`.
3. Concise descriptions for every request parameter and schema field.
