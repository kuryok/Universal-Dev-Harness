# Python FastAPI Web Server Security

Use this for FastAPI APIs and services.

## High-risk areas

- route authorization;
- OAuth/JWT/session validation;
- request body validation;
- file uploads;
- CORS;
- SQL queries;
- background tasks;
- error messages leaking internals.

## Rules

1. Use Pydantic request/response models for all public routes.
2. Validate authorization on every route that accesses user/private data.
3. Never trust IDs from path/query parameters without ownership checks.
4. Keep CORS narrow; do not use `allow_origins=["*"]` with credentials.
5. Limit upload size and file types.
6. Use parameterized DB access through your ORM/query layer.
7. Return generic errors to users; log detailed errors server-side without secrets.
8. Add tests for unauthorized and forbidden paths.

## Examples

### Bad: IDOR/authorization bypass

```python
@app.get("/documents/{document_id}")
def get_document(document_id: int):
    return db.get_document(document_id)
```

### Better

```python
@app.get("/documents/{document_id}")
def get_document(document_id: int, user: User = Depends(require_user)):
    doc = db.get_document_for_user(document_id=document_id, user_id=user.id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Not found")
    return doc
```

### Bad: open CORS with credentials

```python
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)
```

### Better

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)
```

### Upload hardening

```python
ALLOWED_CONTENT_TYPES = {"application/pdf"}
MAX_BYTES = 50 * 1024 * 1024

async def read_limited_upload(file: UploadFile) -> bytes:
    if file.content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(status_code=415, detail="Unsupported file type")
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="File too large")
    return data
```

## Tests to prefer

- unauthenticated request returns 401;
- authenticated user cannot access another user's resource;
- invalid body returns 422;
- oversized upload returns 413;
- unsupported upload returns 415.
