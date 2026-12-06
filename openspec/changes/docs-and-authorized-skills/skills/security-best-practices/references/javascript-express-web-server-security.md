# JavaScript Express Web Server Security

Use this for Express APIs/apps.

## Rules

1. Validate request bodies with a schema validator.
2. Authenticate and authorize every protected route.
3. Do not build SQL/NoSQL queries directly from untrusted input.
4. Limit JSON body size.
5. Keep CORS specific.
6. Use safe error handling; do not return stack traces in production.
7. Do not log secrets or authorization headers.

## Examples

### Bad: unvalidated input

```javascript
app.post('/users', async (req, res) => {
  const user = await createUser(req.body);
  res.json(user);
});
```

### Better

```javascript
import { z } from 'zod';

const CreateUser = z.object({ email: z.string().email(), name: z.string().min(1).max(120) });

app.post('/users', async (req, res, next) => {
  try {
    const input = CreateUser.parse(req.body);
    const user = await createUser(input);
    res.status(201).json(user);
  } catch (error) {
    next(error);
  }
});
```

### Bad: NoSQL injection shape

```javascript
const user = await users.findOne({ email: req.body.email });
```

### Better

```javascript
if (typeof req.body.email !== 'string') return res.sendStatus(400);
const user = await users.findOne({ email: req.body.email });
```
