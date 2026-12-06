# Python Django Web Server Security

Use this for Django apps.

## Rules

1. Keep `DEBUG=False` in production.
2. Keep `SECRET_KEY` out of source control.
3. Use Django ORM parameterization; avoid raw SQL unless necessary.
4. Use Django auth decorators/mixins and object-level permission checks.
5. Keep CSRF protection enabled for browser-mutating requests.
6. Configure `ALLOWED_HOSTS` explicitly.
7. Use secure cookie settings only when deployment uses HTTPS.
8. Validate upload size/type and store outside executable/static code paths.

## Examples

### Bad: missing object ownership check

```python
def invoice_detail(request, invoice_id):
    invoice = Invoice.objects.get(id=invoice_id)
    return render(request, "invoice.html", {"invoice": invoice})
```

### Better

```python
from django.shortcuts import get_object_or_404
from django.contrib.auth.decorators import login_required

@login_required
def invoice_detail(request, invoice_id):
    invoice = get_object_or_404(Invoice, id=invoice_id, owner=request.user)
    return render(request, "invoice.html", {"invoice": invoice})
```

### Bad: raw SQL string formatting

```python
User.objects.raw(f"SELECT * FROM auth_user WHERE email = '{email}'")
```

### Better

```python
User.objects.filter(email=email).first()
```
