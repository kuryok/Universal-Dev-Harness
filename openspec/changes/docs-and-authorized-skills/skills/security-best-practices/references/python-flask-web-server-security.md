# Python Flask Web Server Security

Use this for Flask applications.

## Rules

1. Keep `SECRET_KEY` out of source control.
2. Disable debug mode outside local development.
3. Validate authorization per route.
4. Use CSRF protection for browser forms.
5. Use parameterized queries/ORM methods.
6. Sanitize file uploads with fixed directories, safe names and extension/content checks.
7. Return generic error pages for production.

## Examples

### Bad: debug mode in app code

```python
app.run(debug=True, host="0.0.0.0")
```

### Better

```python
app.run(debug=settings.debug, host="127.0.0.1")
```

### Bad: SQL injection

```python
user = db.execute(f"SELECT * FROM users WHERE email = '{email}'").fetchone()
```

### Better

```python
user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
```

### Bad: upload path traversal

```python
file.save("uploads/" + file.filename)
```

### Better

```python
from pathlib import Path
from werkzeug.utils import secure_filename

UPLOAD_ROOT = Path("uploads").resolve()
filename = secure_filename(file.filename or "upload.bin")
target = (UPLOAD_ROOT / filename).resolve()
# Path.is_relative_to (Python 3.9+) compares path components, not string prefixes.
if not target.is_relative_to(UPLOAD_ROOT):
    abort(400)
file.save(target)
```
