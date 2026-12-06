---
name: "security-best-practices"
description: "Use language/framework-specific security guidance while designing, implementing, or reviewing code. Trigger when the user asks for secure-by-default coding, a security review/report, or when a change touches auth, authorization, sessions, APIs, user input, file upload/download, secrets, database queries, shell execution, deserialization, notebooks, datasets, or web-facing code."
---

# Security Best Practices

## Purpose

Use this skill to keep generated code secure-by-default without turning every task into a large audit.

This skill is intentionally practical:

- identify the languages/frameworks in scope;
- load only the matching files in `references/`;
- apply guidance while coding;
- flag critical/high-impact issues in touched or nearby code;
- produce a full report only when the user explicitly asks for one.

## Workflow

1. Determine the project stack from `openspec/project.md`, dependency files, source tree, and the active OpenSpec change.
2. Load every relevant reference file from `references/`.
3. If the project is full-stack, load one backend reference and one frontend reference.
4. During normal implementation, apply the guidance quietly and report only high-impact findings.
5. If asked for a security review/report, write `security_best_practices_report.md` unless the user names another path.
6. Fix one finding at a time. Do not bundle unrelated security changes.
7. Run the project's validation commands after security fixes. When the Harness runs them, the trusted executor produces the official result; do not bypass sandbox restrictions or edit protected tests.

## Reference selection

Use the most specific file first, then the general file if present.

Examples:

```text
FastAPI API:
  references/python-fastapi-web-server-security.md

Flask app:
  references/python-flask-web-server-security.md

Django app:
  references/python-django-web-server-security.md

Python scripts/backend without web framework:
  references/python-general-backend-security.md

Notebook/data-science workflow:
  references/python-data-science-security.md

Express API:
  references/javascript-express-web-server-security.md

React frontend:
  references/javascript-typescript-react-web-frontend-security.md

Next.js app:
  references/javascript-typescript-nextjs-web-server-security.md

Vue frontend:
  references/javascript-typescript-vue-web-frontend-security.md

jQuery frontend:
  references/javascript-jquery-web-frontend-security.md

Plain frontend:
  references/javascript-general-web-frontend-security.md

Go backend:
  references/golang-general-backend-security.md
```

## Normal output mode

Do not produce a long checklist by default. For normal coding tasks, output only:

```text
Security notes:
- <only critical/high-impact item, if any>
```

If there are no meaningful findings, do not add noise.

## Report mode

When explicitly asked for a report, include:

```text
# Security Best Practices Report

## Executive summary

## Critical
SEC-001 ...

## High
SEC-002 ...

## Medium
SEC-003 ...

## Low / hardening
SEC-004 ...

## Fix plan
```

Each finding should include:

- file and line number when available;
- impact in one sentence;
- concrete fix;
- regression risk;
- validation command to run.

## General rules

- Never commit secrets, tokens, passwords, `.env`, cookies, session values or private keys.
- Prefer allowlists over denylists for user-controlled input.
- Prefer parameterized queries over string-built SQL.
- Never use `eval`, `exec`, unsafe deserialization or shell execution with unsanitized input.
- Use random public identifiers instead of incrementing IDs when IDs are exposed externally.
- Treat file uploads/downloads as high-risk boundaries.
- Do not recommend HSTS/TLS/cookie `Secure` blindly for local-only development; make production security conditional on deployment context.
- Do not weaken functionality or tests to force a security fix through.
- If a security rule conflicts with a project-specific requirement, stop and surface the tradeoff.
