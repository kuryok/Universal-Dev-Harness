# Go General Backend Security

Use this for Go APIs, CLIs and backend services.

## Rules

1. Use `context.Context` and timeouts for external calls.
2. Use parameterized SQL queries.
3. Validate file paths and avoid path traversal.
4. Do not log secrets or authorization headers.
5. Validate request bodies and sizes.
6. Avoid command execution with untrusted input.
7. Return generic errors to users; log sanitized details.

## Examples

### Bad: SQL injection

```go
query := "SELECT * FROM users WHERE email = '" + email + "'"
rows, err := db.Query(query)
```

### Better

```go
rows, err := db.QueryContext(ctx, "SELECT * FROM users WHERE email = ?", email)
```

### Bad: path traversal

```go
http.ServeFile(w, r, "./files/"+r.URL.Query().Get("name"))
```

### Better

```go
base := filepath.Clean("./files")
name := filepath.Base(r.URL.Query().Get("name"))
path := filepath.Join(base, name)
http.ServeFile(w, r, path)
```
