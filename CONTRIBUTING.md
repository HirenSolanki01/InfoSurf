# Contributing to InfoSurf

Thank you for helping improve InfoSurf! Please follow these security and code-quality conventions when opening a pull request.

## Local Setup

1. Clone the repository and configure your local environment files (`backend/.env` and `frontend/.env`) from the `.env.example` templates. **Never commit `.env` files, database files, or API keys.**
2. Install pre-commit hooks:
   ```bash
   pip install pre-commit
   pre-commit install
   ```

## Coding & Security Standards

- **Backend (Python 3.13):**
  - Include type annotations and concise docstrings for new functions and modules.
  - Use `logging` instead of `print()`, and never log secrets or return raw exception messages (`str(e)`) in API responses.
  - Validate user/workspace ownership on every resource route (`verify_workspace_owner`) and route outbound HTTP fetches through `app/services/safe_http.py`.
  - Add or update schema migrations cleanly with `alembic revision --autogenerate` whenever modifying `app/models.py`.
- **Frontend (React 19 + Vite):**
  - Never persist JWTs or API keys in `localStorage` / `sessionStorage`.
  - Never use `dangerouslySetInnerHTML`; render Markdown through `MessageBubble` (`react-markdown` + `rehype-sanitize`) and validate external links (`isSafeExternalUrl`).
  - Keep modals accessible via `AccessibleModal` (focus trap, `Escape` handling, ARIA roles/labels).

## Pre-PR Verification Checklist

```bash
# Backend
cd backend
ruff check .
mypy app
pytest --cov=app --cov-fail-under=80

# Frontend
cd frontend
npm run lint
npm test
npm run build
```

Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat(...)`, `fix(...)`, `refactor(...)`, `test(...)`, `chore(...)`, `docs(...)`).

