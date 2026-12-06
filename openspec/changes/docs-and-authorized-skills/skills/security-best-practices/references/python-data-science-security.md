# Python Data Science / Notebook Security

Use this for notebooks, pandas scripts, ML prototypes, dataset processing and model-loading code.

## High-risk areas

- secrets in notebooks;
- notebook outputs containing tokens/PII;
- untrusted datasets;
- pickle/joblib/model loading;
- `eval` over dataframe columns;
- downloaded files used without validation;
- large/sensitive files committed by mistake.

## Rules

1. Do not store API keys in notebooks.
2. Clear outputs before committing notebooks when outputs may contain PII/secrets.
3. Do not load pickle/joblib files from untrusted sources.
4. Prefer safe formats: CSV/Parquet/JSON for data, safetensors/ONNX where applicable for models.
5. Validate dataset schema before processing.
6. Avoid `eval`, `exec`, `DataFrame.query` with untrusted expressions, and dynamic imports from data.
7. Do not commit raw private datasets; keep paths in `.gitignore`.
8. Add sampling/redaction before logging or exporting rows.

## Examples

### Bad: token in notebook/code

```python
client = Client(api_key="sk-...")
```

### Better

```python
import os

api_key = os.environ["API_KEY"]
client = Client(api_key=api_key)
```

### Bad: untrusted pickle/model load

```python
import pickle
model = pickle.load(open("downloaded_model.pkl", "rb"))
```

### Better

```python
from pathlib import Path

TRUSTED_MODEL_DIR = Path("models/trusted").resolve()
model_path = (TRUSTED_MODEL_DIR / "model.onnx").resolve()
# Path.is_relative_to (Python 3.9+) compares path components, not string prefixes.
if not model_path.is_relative_to(TRUSTED_MODEL_DIR):
    raise ValueError("invalid model path")
# Load with a safer runtime/format for your stack.
```

### Dataset validation pattern

```python
REQUIRED_COLUMNS = {"id", "created_at", "amount"}
missing = REQUIRED_COLUMNS - set(df.columns)
if missing:
    raise ValueError(f"missing columns: {sorted(missing)}")
```

## Commit checklist

- [ ] `.env`, keys and tokens are not committed.
- [ ] notebook outputs are clean or intentionally retained.
- [ ] private datasets are ignored.
- [ ] model files are trusted or verified.
- [ ] exported reports do not include unintended PII.
