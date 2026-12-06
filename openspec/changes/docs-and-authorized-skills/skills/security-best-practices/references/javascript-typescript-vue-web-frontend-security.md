# JavaScript/TypeScript Vue Frontend Security

Use this for Vue frontends.

## Rules

1. Prefer interpolation (`{{ value }}`) for user text.
2. Avoid `v-html` with user-controlled content.
3. Do not store secrets in the frontend bundle.
4. Validate redirects and external links.
5. Keep authorization checks on the backend.

## Examples

### Good

```vue
<template>
  <p>{{ user.name }}</p>
</template>
```

### Bad

```vue
<template>
  <div v-html="commentHtml" />
</template>
```

### Better when HTML is required

```vue
<script setup lang="ts">
import DOMPurify from 'dompurify'
const safeHtml = computed(() => DOMPurify.sanitize(commentHtml.value))
</script>

<template>
  <div v-html="safeHtml" />
</template>
```
