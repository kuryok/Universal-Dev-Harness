# JavaScript jQuery Frontend Security

Use this for legacy jQuery frontends.

## Rules

1. Use `.text()` for user-controlled text.
2. Avoid `.html()` with user input.
3. Validate AJAX response assumptions.
4. Do not build selectors from untrusted input without escaping.
5. Validate redirects.

## Examples

### Bad: XSS

```javascript
$('#message').html(userMessage);
```

### Better

```javascript
$('#message').text(userMessage);
```

### Bad: unsafe attribute URL

```javascript
$('#next').attr('href', nextUrl);
```

### Better

```javascript
const url = new URL(nextUrl, window.location.origin);
if (url.origin !== window.location.origin) throw new Error('invalid URL');
$('#next').attr('href', url.pathname + url.search);
```
