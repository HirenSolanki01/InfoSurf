# Security Policy & Threat Model

## Supported Versions

Only the current hardened release branch (`main` / `hardening/*`) receives security fixes.

## Reporting a Vulnerability (Responsible Disclosure)

Please **do not** open a public GitHub issue for suspected security vulnerabilities.

1. Contact the repository maintainers privately via GitHub Security Advisories (`Security -> Advisories -> Report a vulnerability`) or direct private email if configured in your fork.
2. Include a minimal reproduction, affected endpoint/component, impact assessment, and any suggested remediation.
3. We aim to acknowledge reports within **48 hours** and provide a remediation plan or patch timeline within **7 business days**.

---

## Threat Model

### Protected Assets
- User credentials (`Argon2id` hashes) and session state (15-min JWT access tokens + hashed rotating `RefreshToken` records)
- Multi-tenant workspace documents, extracted text, Qdrant Cloud embeddings, and chat transcripts
- Server-side LLM and Qdrant Cloud API credentials (`QDRANT_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`, `GITHUB_TOKEN`, `SECRET_KEY`)
- Host/network boundary (preventing SSRF into cloud metadata `169.254.169.254` or internal services)

### Threat Actors & Controls

| Threat | Mitigation Implemented in InfoSurf |
| --- | --- |
| **Credential Stuffing / Weak Hashing** | Argon2id password hashing (`argon2-cffi`), transparent upgrade of legacy PBKDF2 hashes, timing-safe dummy check on unknown emails, 5-attempt / 15-min account lockout, per-IP/email rate limiting (`429`). |
| **Token Theft via XSS / CSRF** | Access token held in JS memory only (never `localStorage`); refresh token in `HttpOnly`, `SameSite=Strict`, `Path=/api/auth` cookie (`Secure` in production); CSRF guarded by `X-Requested-With` custom header + `Origin` check + token rotation with reuse revocation. |
| **Cross-Tenant Data Leakage (IDOR)** | `verify_workspace_owner` enforces `(workspace_id, user_id)` ownership on every route; Qdrant Cloud queries and deletes enforce mandatory `user_id` + `workspace_id` payload filters (`PayloadSchemaType.KEYWORD` / `INTEGER`). |
| **SSRF via Web / YouTube / GitHub Links** | All outbound fetches route through `app/services/safe_http.py`: HTTPS/HTTP scheme allowlist, port `80/443` only, userinfo rejection, DNS resolution & IPv4/IPv6 private/loopback/link-local/CGNAT rejection before connect, IP pinning (`SSRFBlockedError`), manual redirect hop re-validation, TLS verification enforced, response byte caps. |
| **Malicious Uploads / Zip Bombs / Leaked Repo Secrets** | PDF magic-byte check (`%PDF-`), page/timeout/size limits (`15 MB`, `300` pages), ZIP compression-ratio & uncompressed-size checks (`MAX_GITHUB_ZIP_MB`), path-traversal & symlink rejection, `.env` / credential file exclusion, and regex secret redaction prior to indexing. |
| **Prompt Injection & Data Exfiltration via LLM** | Untrusted retrieved text wrapped in `<context>` delimiters with system-role separation and anti-injection instructions; citation indices post-validated against retrieved chunks; client cannot supply `apiKey` or arbitrary Ollama URLs in chat queries (`ChatQuery` uses `extra="forbid"`); optional user Gemini/OpenAI keys saved via `/api/settings/api-keys` are encrypted at rest per user in `user_llm_keys`, never returned raw (masked `••••` hints only), and never persisted in `localStorage`; model choices restricted to server allowlists. |
| **Stored / Reflected XSS in Browser** | Zero `dangerouslySetInnerHTML`; Markdown rendered with `react-markdown` + `rehype-sanitize`; citation/markdown links verified as `http:`/`https:` (`rel="noopener noreferrer"`); strict `<meta>` + Nginx CSP (`script-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`). |
| **Information Disclosure in Errors / Logs** | Global exception handler logs stack traces with `X-Request-ID` server-side while returning generic JSON errors; `SecretStr` prevents keys from appearing in `repr()` or logs; `/docs` and `/openapi.json` disabled when `ENVIRONMENT=production`. |

