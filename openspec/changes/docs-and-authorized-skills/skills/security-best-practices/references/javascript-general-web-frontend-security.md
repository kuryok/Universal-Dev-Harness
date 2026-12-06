# JavaScript General Web Frontend Security

Use this for browser code without a specific framework.

## Rules

1. Prefer `textContent` over `innerHTML` for user-controlled text.
2. Do not put secrets in frontend code.
3. Validate URLs before navigation or redirects.
4. Use `rel="noopener noreferrer"` for external `_blank` links.
5. Treat localStorage/sessionStorage as readable by injected script; do not store long-lived secrets there.
6. Keep auth decisions on the server. Frontend checks are UX only.

## Examples

### Bad: DOM XSS

```javascript
document.querySelector("#name").innerHTML = user.name;
```

### Better

```javascript
document.querySelector("#name").textContent = user.name;
```

### Bad: unsafe redirect

```javascript
window.location = new URLSearchParams(location.search).get("next");
```

### Better

```javascript
const raw = new URLSearchParams(location.search).get("next") || "/";
const url = new URL(raw, location.origin);
if (url.origin !== location.origin || url.protocol !== location.protocol) throw new Error("invalid redirect");
window.location.assign(url.href);
```
