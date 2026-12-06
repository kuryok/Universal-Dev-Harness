# Python General Backend Security

Use this for Python CLIs, automation scripts, workers, APIs without a specific framework, and service code.

## High-risk areas

- secrets and `.env` handling;
- shell command execution;
- filesystem reads/writes;
- YAML/pickle/joblib deserialization;
- SQL or query construction;
- HTTP requests to user-provided URLs;
- logging sensitive data.

## Rules

1. Do not hard-code secrets.
2. Load secrets from environment variables or a secret store.
3. Never log credentials, API tokens, cookies, authorization headers or full `.env` values.
4. Use `subprocess.run([...], shell=False)` with argument arrays.
5. Avoid `eval()` and `exec()`.
6. Avoid `pickle.loads()`, `yaml.load()` with unsafe loaders and untrusted `joblib` models.
7. Use parameterized queries for SQL.
8. Validate paths before file read/write operations.
9. Use explicit network timeouts.
10. Fail closed on permission or validation errors.

## Examples

### Bad: shell injection

```python
import subprocess

def ping(host: str) -> None:
    subprocess.run(f"ping -c 1 {host}", shell=True)
```

### Better

```python
import subprocess

def ping(host: str) -> None:
    subprocess.run(["ping", "-c", "1", host], check=True, shell=False, timeout=10)
```

### Bad: unsafe YAML

```python
import yaml
config = yaml.load(open("config.yaml", encoding="utf-8"), Loader=yaml.Loader)
```

### Better

```python
import yaml
from pathlib import Path

config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
```

### Bad: leaking secrets

```python
print(os.environ)
```

### Better

```python
print("Loaded required environment variables: OPENAI_API_KEY=<redacted>")
```

## Review checklist

- [ ] No secrets committed or printed.
- [ ] No unsafe shell execution.
- [ ] No unsafe deserialization.
- [ ] SQL/query strings are parameterized.
- [ ] File paths are validated and constrained to expected roots.
- [ ] External HTTP calls have timeouts.
