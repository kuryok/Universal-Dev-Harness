# JavaScript/TypeScript React Frontend Security

Use this for React frontends.

## Rules

1. React escapes text by default; keep user data in normal JSX text nodes.
2. Avoid `dangerouslySetInnerHTML`. If unavoidable, sanitize with a maintained sanitizer and document why.
3. Do not store long-lived tokens in localStorage when a safer auth architecture is available.
4. Never embed backend secrets in React env vars or bundles.
5. Validate redirect destinations.
6. Treat frontend route guards as UX only; enforce authorization server-side.

## Examples

### Good: escaped by default

```tsx
export function Profile({ name }: { name: string }) {
  return <p>{name}</p>;
}
```

### Bad

```tsx
<div dangerouslySetInnerHTML={{ __html: commentHtml }} />
```

### Better when HTML is required

```tsx
import DOMPurify from 'dompurify';

<div dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(commentHtml) }} />
```
