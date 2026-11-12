"""Hardened parsers for PDFs, web pages, GitHub archives, and YouTube transcripts."""

from __future__ import annotations

import concurrent.futures
import fnmatch
import io
import logging
import re
import stat
import zipfile
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from pypdf import PdfReader
from youtube_transcript_api import YouTubeTranscriptApi

from app.config import settings
from app.services.safe_http import (
    WEB_ALLOWED_CONTENT_TYPES,
    SafeHTTPError,
    normalize_url,
    safe_get,
)
from app.services.secret_scanner import redact_secrets

logger = logging.getLogger(__name__)

_GITHUB_HOSTS: frozenset[str] = frozenset({"github.com", "api.github.com", "codeload.github.com"})
_YOUTUBE_HOSTS: frozenset[str] = frozenset({"www.youtube.com", "youtube.com"})
_GITHUB_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")

_SUPPORTED_GITHUB_EXTS: tuple[str, ...] = (
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".html",
    ".css",
    ".json",
    ".md",
    ".txt",
    ".rs",
    ".go",
    ".java",
    ".cpp",
    ".c",
    ".h",
    ".hpp",
    ".yml",
    ".yaml",
    ".toml",
    ".sh",
    ".bat",
    ".ps1",
    ".sql",
    ".dockerfile",
    ".xml",
    ".vue",
    ".svelte",
    ".rb",
    ".php",
    ".cs",
    ".kt",
    ".swift",
    ".m",
    ".dart",
    ".rst",
)
_SUPPORTED_GITHUB_FILENAMES: frozenset[str] = frozenset(
    {"readme", "license", "changelog", "dockerfile", "makefile", "gemfile"}
)
_IGNORED_GITHUB_DIRS: tuple[str, ...] = (
    "node_modules/",
    ".git/",
    "__pycache__/",
    "dist/",
    "build/",
    "venv/",
    ".venv/",
    "env/",
)
_LOCK_FILENAMES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "cargo.lock",
        "go.sum",
        "composer.lock",
        "gemfile.lock",
        "pipfile.lock",
    }
)
_DENY_FILENAME_PATTERNS: tuple[str, ...] = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "id_rsa*",
    "id_ed25519*",
    "*.p12",
    "*.pfx",
    "*.keystore",
    "*secret*",
    "*credentials*",
    "*.kdbx",
    ".htpasswd",
)
_MAX_GITHUB_FILE_BYTES = 500_000
_MAX_ZIP_COMPRESSION_RATIO = 100.0


def sanitize_filename(raw_filename: str, max_length: int = 120) -> str:
    """Strip directory paths/control characters and clamp display filename length."""
    normalized = (raw_filename or "").replace("\\", "/").split("/")[-1]
    cleaned = _CONTROL_CHARS_RE.sub("", normalized).strip()
    cleaned = _SAFE_FILENAME_RE.sub("_", cleaned).lstrip(".")
    if not cleaned:
        return "document.pdf"
    if len(cleaned) <= max_length:
        return cleaned
    if cleaned.lower().endswith(".pdf"):
        stem_budget = max(1, max_length - 4)
        return f"{cleaned[:stem_budget]}.pdf"
    return cleaned[:max_length]


def extract_youtube_video_id(url: str) -> str | None:
    """Extract the 11-char YouTube video ID from supported YouTube URL formats."""
    if not url:
        return None
    cleaned = url.strip()
    if re.fullmatch(r"[a-zA-Z0-9_-]{11}", cleaned):
        return cleaned

    patterns = (
        r"(?:v=|/v/|/embed/|/shorts/|/live/|youtu\.be/)([a-zA-Z0-9_-]{11})",
        r"youtube\.com/watch\?.*v=([a-zA-Z0-9_-]{11})",
    )
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if match:
            return match.group(1)
    return None


def validate_pdf_upload(file_bytes: bytes, raw_filename: str) -> str:
    """Validate uploaded PDF filename, magic bytes, size limit, encryption, and page count."""
    safe_name = sanitize_filename(raw_filename)
    if not safe_name.lower().endswith(".pdf"):
        raise ValueError("Only PDF file uploads are currently supported.")

    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    if not file_bytes:
        raise ValueError("Uploaded PDF file is empty.")
    if len(file_bytes) > max_bytes:
        raise ValueError(f"PDF exceeds maximum upload size of {settings.MAX_UPLOAD_MB} MB.")
    if not file_bytes.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF file signature.")

    try:
        pdf = PdfReader(io.BytesIO(file_bytes))
    except Exception as exc:
        raise ValueError("Could not read PDF structure.") from exc

    if pdf.is_encrypted:
        raise ValueError("Encrypted or password-protected PDF files are not supported.")

    if len(pdf.pages) > settings.MAX_PDF_PAGES:
        raise ValueError(
            f"PDF exceeds the maximum page limit of {settings.MAX_PDF_PAGES} pages."
        )

    return safe_name


def _extract_pdf_pages_text(file_bytes: bytes) -> str:
    """Synchronously extract text page-by-page from validated PDF bytes."""
    pdf = PdfReader(io.BytesIO(file_bytes))
    if pdf.is_encrypted:
        raise ValueError("Encrypted or password-protected PDF files are not supported.")
    if len(pdf.pages) > settings.MAX_PDF_PAGES:
        raise ValueError(
            f"PDF exceeds the maximum page limit of {settings.MAX_PDF_PAGES} pages."
        )

    text_pages: list[str] = []
    for index, page in enumerate(pdf.pages, start=1):
        page_text = page.extract_text()
        if page_text and page_text.strip():
            text_pages.append(f"--- Page {index} ---\n{page_text}")

    if not text_pages:
        raise ValueError("Could not extract any text from the PDF file.")
    return "\n\n".join(text_pages)


def parse_pdf(file_bytes: bytes) -> str:
    """Extract and redact text from validated PDF bytes within a strict execution timeout."""
    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    if not file_bytes or len(file_bytes) > max_bytes:
        raise ValueError(f"PDF size must be between 1 byte and {settings.MAX_UPLOAD_MB} MB.")
    if not file_bytes.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF file signature.")

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = executor.submit(_extract_pdf_pages_text, file_bytes)
    try:
        raw_text = future.result(timeout=float(settings.PDF_PARSE_TIMEOUT_SECONDS))
    except concurrent.futures.TimeoutError as exc:
        future.cancel()
        raise ValueError("PDF parsing timed out.") from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    redacted, redactions = redact_secrets(raw_text)
    if redactions > 0:
        logger.info("Redacted %d secret pattern(s) during PDF ingestion", redactions)
    return redacted


def parse_web_url(url: str) -> dict[str, str]:
    """Fetch and extract readable text from a public HTTP(S) web page safely."""
    response = safe_get(
        url,
        allowed_content_types=WEB_ALLOWED_CONTENT_TYPES,
        max_bytes=settings.MAX_WEB_BYTES,
    )
    if response.status_code >= 400:
        raise ValueError(f"Target website returned HTTP status {response.status_code}.")

    content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
    final_url = response.url
    fallback_title = urlsplit(final_url).hostname or "Web Source"

    if content_type == "text/plain":
        cleaned_text = response.text.strip()
        title = fallback_title
    else:
        soup = BeautifulSoup(response.text, "html.parser")
        title = ""
        if soup.title and isinstance(soup.title.string, str):
            title = soup.title.string.strip()
        if not title:
            og_title = soup.find("meta", property="og:title")
            if og_title is not None:
                og_content = og_title.get("content")
                if isinstance(og_content, str):
                    title = og_content.strip()
        if not title:
            title = fallback_title

        for element in soup(
            ["script", "style", "nav", "header", "footer", "noscript", "meta", "iframe", "svg", "button"]
        ):
            element.decompose()

        raw_lines = (line.strip() for line in soup.get_text(separator="\n").splitlines())
        chunks = (phrase.strip() for line in raw_lines for phrase in line.split("  "))
        cleaned_text = "\n".join(chunk for chunk in chunks if chunk)

    if not cleaned_text.strip():
        raise ValueError("The web page does not contain extractable text content.")

    redacted, redactions = redact_secrets(cleaned_text)
    if redactions > 0:
        logger.info("Redacted %d secret pattern(s) during website ingestion", redactions)

    return {
        "title": title,
        "content": redacted,
        "url": final_url,
    }


def validate_github_repo_url(url: str) -> tuple[str, str, str]:
    """Validate a public github.com/owner/repo URL strictly."""
    canonical = normalize_url(url)
    parsed = urlsplit(canonical)
    if (parsed.hostname or "").lower() != "github.com":
        raise ValueError("GitHub URL must point to github.com.")

    path_parts = [part for part in parsed.path.split("/") if part]
    if len(path_parts) < 2:
        raise ValueError(
            "Invalid GitHub URL. Must be in the format 'https://github.com/owner/repo'."
        )

    owner = path_parts[0]
    repo = path_parts[1].removesuffix(".git")
    if (
        owner in {".", ".."}
        or repo in {".", ".."}
        or not _GITHUB_SEGMENT_RE.fullmatch(owner)
        or not _GITHUB_SEGMENT_RE.fullmatch(repo)
    ):
        raise ValueError("Invalid GitHub repository owner or name.")

    return owner, repo, f"https://github.com/{owner}/{repo}"


def _is_denied_repo_file(clean_path: str, base_name: str) -> bool:
    """Return True if a repository file matches secret, key, lock, or minified deny rules."""
    lower_path = clean_path.lower()
    lower_base = base_name.lower()

    if lower_base in _LOCK_FILENAMES:
        return True
    if lower_base.endswith((".min.js", ".min.css", ".map")):
        return True

    for part in PurePosixPath(lower_path).parts:
        for pattern in _DENY_FILENAME_PATTERNS:
            if fnmatch.fnmatch(part, pattern):
                return True
    return False


def _validate_zip_member(file_info: zipfile.ZipInfo) -> str | None:
    """Validate archive member path safety and skip directories/symlinks/root entries."""
    raw_name = file_info.filename
    if "\\" in raw_name or raw_name.startswith("/") or ":" in raw_name:
        raise ValueError("Archive contains unsafe path characters.")

    posix_parts = PurePosixPath(raw_name).parts
    if any(part == ".." for part in posix_parts):
        raise ValueError("Archive contains path traversal entry.")

    mode = (file_info.external_attr >> 16) & 0o170000
    if mode == stat.S_IFLNK:
        return None

    if file_info.is_dir():
        return None

    if len(posix_parts) <= 1:
        return None

    return "/".join(posix_parts[1:])


def parse_github_repo(url: str) -> list[dict[str, str]]:
    """Safely download and extract text/code files from a public GitHub repository."""
    owner, repo, _canonical_url = validate_github_repo_url(url)

    api_headers: dict[str, str] = {"Accept": "application/vnd.github+json"}
    if settings.GITHUB_TOKEN is not None:
        token = settings.GITHUB_TOKEN.get_secret_value().strip()
        if token:
            api_headers["Authorization"] = f"Bearer {token}"

    default_branch = "main"
    try:
        api_resp = safe_get(
            f"https://api.github.com/repos/{owner}/{repo}",
            headers=api_headers,
            allowed_hosts=_GITHUB_HOSTS,
            max_bytes=1_000_000,
        )
        if api_resp.status_code == 200:
            candidate = api_resp.json().get("default_branch")
            if isinstance(candidate, str) and candidate.strip():
                default_branch = candidate.strip()
    except (SafeHTTPError, ValueError, KeyError, OSError):
        logger.debug("Falling back to common default branch names for %s/%s", owner, repo)

    branches_to_try = list(dict.fromkeys([default_branch, "main", "master", "dev"]))
    max_zip_bytes = settings.MAX_GITHUB_ZIP_MB * 1024 * 1024
    zip_bytes: bytes | None = None

    for branch in branches_to_try:
        zip_url = f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"
        try:
            resp = safe_get(
                zip_url,
                headers=api_headers,
                allowed_hosts=_GITHUB_HOSTS,
                max_bytes=max_zip_bytes,
            )
            if resp.status_code == 200 and resp.content:
                zip_bytes = resp.content
                break
        except (SafeHTTPError, ValueError, OSError):
            continue

    if zip_bytes is None:
        raise ValueError(
            f"Could not download GitHub repository archive for '{owner}/{repo}'. "
            "Please ensure the repository is public."
        )

    files: list[dict[str, str]] = []
    max_files = settings.MAX_GITHUB_FILES
    max_total_uncompressed = max_zip_bytes * 4
    total_uncompressed = 0

    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zip_ref:
            for file_info in zip_ref.infolist():
                clean_path = _validate_zip_member(file_info)
                if clean_path is None:
                    continue

                if (
                    file_info.file_size > 1_048_576
                    and (file_info.file_size / max(file_info.compress_size, 1))
                    > _MAX_ZIP_COMPRESSION_RATIO
                ):
                    raise ValueError(
                        "GitHub archive rejected due to suspicious compression ratio."
                    )

                total_uncompressed += max(0, file_info.file_size)
                if total_uncompressed > max_total_uncompressed or (
                    total_uncompressed > 5 * 1024 * 1024
                    and (total_uncompressed / max(len(zip_bytes), 1)) > 50.0
                ):
                    raise ValueError(
                        "GitHub archive rejected due to excessive uncompressed size."
                    )

                if len(files) >= max_files:
                    continue
                if file_info.file_size > _MAX_GITHUB_FILE_BYTES:
                    continue

                base_name = clean_path.split("/")[-1].lower()
                if any(ignored in clean_path for ignored in _IGNORED_GITHUB_DIRS):
                    continue
                if _is_denied_repo_file(clean_path, base_name):
                    continue

                is_supported = (
                    clean_path.lower().endswith(_SUPPORTED_GITHUB_EXTS)
                    or base_name in _SUPPORTED_GITHUB_FILENAMES
                )
                if not is_supported:
                    continue

                with zip_ref.open(file_info) as entry_file:
                    raw_bytes = entry_file.read(_MAX_GITHUB_FILE_BYTES + 1)
                if len(raw_bytes) > _MAX_GITHUB_FILE_BYTES or b"\x00" in raw_bytes:
                    continue

                decoded = raw_bytes.decode("utf-8", errors="ignore")
                if decoded.strip():
                    redacted, _count = redact_secrets(decoded)
                    files.append({"name": clean_path, "content": redacted})
    except zipfile.BadZipFile as exc:
        raise ValueError("Downloaded GitHub archive is invalid or corrupted.") from exc

    if not files:
        raise ValueError(
            f"No matching code or text files found in GitHub repository '{owner}/{repo}'."
        )

    return files


def parse_youtube_transcript(url: str) -> dict[str, str]:
    """Fetch a YouTube video's title, author, and transcript (or description fallback)."""
    video_id = extract_youtube_video_id(url)
    if not video_id:
        raise ValueError("Could not extract a valid YouTube Video ID from URL.")

    watch_url = f"https://www.youtube.com/watch?v={video_id}"
    title = f"YouTube Video ({video_id})"
    author = "YouTube"

    try:
        oembed_url = f"https://www.youtube.com/oembed?url={watch_url}&format=json"
        oembed_resp = safe_get(
            oembed_url,
            allowed_hosts=_YOUTUBE_HOSTS,
            max_bytes=512_000,
        )
        if oembed_resp.status_code == 200:
            data = oembed_resp.json()
            if isinstance(data.get("title"), str) and data["title"].strip():
                title = data["title"].strip()
            if isinstance(data.get("author_name"), str) and data["author_name"].strip():
                author = data["author_name"].strip()
    except (SafeHTTPError, ValueError, KeyError, OSError):
        logger.debug("Could not fetch YouTube oEmbed metadata for video_id=%s", video_id)

    transcript_text = ""
    try:
        api = YouTubeTranscriptApi()
        fetched = api.fetch(video_id)
        lines = [snippet.text for snippet in fetched if getattr(snippet, "text", "").strip()]
        transcript_text = "\n".join(lines).strip()
    except Exception:  # noqa: BLE001
        logger.debug("Captions unavailable for YouTube video_id=%s; falling back to page metadata", video_id)

    if not transcript_text:
        desc = ""
        try:
            watch_resp = safe_get(
                watch_url,
                allowed_hosts=_YOUTUBE_HOSTS,
                allowed_content_types=WEB_ALLOWED_CONTENT_TYPES,
                max_bytes=settings.MAX_WEB_BYTES,
            )
            if watch_resp.status_code == 200:
                soup = BeautifulSoup(watch_resp.text, "html.parser")
                meta_desc = soup.find("meta", attrs={"name": "description"}) or soup.find(
                    "meta", property="og:description"
                )
                if meta_desc is not None:
                    meta_content = meta_desc.get("content")
                    if isinstance(meta_content, str):
                        desc = meta_content.strip()
        except (SafeHTTPError, ValueError, OSError):
            logger.debug("YouTube watch page fallback failed for video_id=%s", video_id)

        transcript_text = (
            f"Title: {title}\n"
            f"Author/Channel: {author}\n"
            f"Video URL: {watch_url}\n\n"
            f"Description & Notes:\n{desc}\n"
            "(Closed captions were not available for this video, so metadata was indexed)."
        )

    redacted, _count = redact_secrets(transcript_text)
    return {
        "title": title,
        "author": author,
        "content": redacted,
        "video_id": video_id,
        "url": watch_url,
    }
