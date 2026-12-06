# JavaScript/TypeScript Next.js Security

Use this for Next.js apps, route handlers and server actions.

## Rules

1. Keep secrets only in server-side environment variables.
2. Never expose secret values through `NEXT_PUBLIC_` variables.
3. Validate input in route handlers and server actions.
4. Re-check authorization on the server for every mutation/read of private data.
5. Use safe redirects and allowed destinations.
6. Avoid passing sensitive data into client components.
7. Use framework cache/revalidation intentionally; do not cache private user data incorrectly.

## Examples

### Bad: server action trusts client user id

```typescript
export async function deletePost(postId: string, userId: string) {
  await db.post.delete({ where: { id: postId, userId } });
}
```

### Better

```typescript
export async function deletePost(postId: string) {
  const user = await requireUser();
  await db.post.delete({ where: { id: postId, userId: user.id } });
}
```

### Bad: exposing secret

```env
NEXT_PUBLIC_API_SECRET=secret
```

### Better

```env
API_SECRET=secret
```
