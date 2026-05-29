"""Bitbucket Server and GitLab v4 REST API clients.

Minimal but complete: paginate, authenticate, fetch merged PRs with diffs and
review comments. Returns data in the common `PRMetadata` / `ChangedFile` /
`ReviewComment` schema so the fetcher orchestrator can treat both uniformly.

No async. requests-based. Honors token auth.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Iterable, Iterator, Optional

import requests

from harness.schemas import ChangedFile, PRMetadata, ReviewComment


DEFAULT_TIMEOUT = 30
MAX_RETRIES = 4


class ProviderError(RuntimeError):
    pass


@dataclass(frozen=True)
class RepoDescriptor:
    provider: str
    project: str
    slug: str
    default_branch: Optional[str] = None
    last_pushed_at: Optional[str] = None


@dataclass(frozen=True)
class PRSummary:
    provider: str
    project: str
    slug: str
    number: int
    title: str
    state: str
    merged_at: Optional[str]


class Provider(ABC):
    """Common interface for Bitbucket Server and GitLab REST v4."""

    name: str = ""

    @abstractmethod
    def list_repositories(self, limit: int = 500) -> list[RepoDescriptor]: ...

    @abstractmethod
    def list_merged_prs(
        self, repo: RepoDescriptor, since_iso: Optional[str] = None, limit: int = 100
    ) -> list[PRSummary]: ...

    @abstractmethod
    def get_pr_bundle(
        self, summary: PRSummary
    ) -> tuple[PRMetadata, list[ChangedFile], list[ReviewComment]]: ...


# ---------- helpers ----------


def _request_with_retry(
    session: requests.Session,
    method: str,
    url: str,
    *,
    params: Optional[dict] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> requests.Response:
    """GET with exponential backoff on 429/5xx."""
    delay = 1.0
    last_exc: Optional[Exception] = None
    for _ in range(MAX_RETRIES):
        try:
            r = session.request(method, url, params=params, timeout=timeout)
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(delay)
                delay = min(delay * 2, 30.0)
                continue
            return r
        except requests.RequestException as exc:
            last_exc = exc
            time.sleep(delay)
            delay = min(delay * 2, 30.0)
    if last_exc:
        raise ProviderError(f"request failed after retries: {method} {url}: {last_exc}")
    raise ProviderError(f"request failed after retries: {method} {url}")


# ---------- Bitbucket Server ----------


class BitbucketServerProvider(Provider):
    name = "bitbucket"

    def __init__(self, base_url: str, token: str, verify_tls: bool = True):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.verify = verify_tls
        self.session.headers.update(
            {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        )

    def _api(self, path: str) -> str:
        return f"{self.base_url}/rest/api/1.0{path}"

    def _paginate(
        self, url: str, params: Optional[dict] = None, limit_total: int = 500
    ) -> Iterator[dict]:
        start = 0
        page_size = 100
        params = dict(params or {})
        while True:
            params.update({"start": start, "limit": page_size})
            r = _request_with_retry(self.session, "GET", url, params=params)
            if r.status_code >= 400:
                raise ProviderError(f"bitbucket {r.status_code}: {r.text[:300]}")
            payload = r.json()
            for v in payload.get("values", []):
                yield v
            if payload.get("isLastPage", True):
                return
            start = payload.get("nextPageStart", start + page_size)
            if start >= limit_total:
                return

    def list_repositories(self, limit: int = 500) -> list[RepoDescriptor]:
        repos: list[RepoDescriptor] = []
        for p in self._paginate(self._api("/projects"), limit_total=limit):
            project_key = p["key"]
            for r in self._paginate(self._api(f"/projects/{project_key}/repos"), limit_total=limit):
                repos.append(
                    RepoDescriptor(
                        provider=self.name,
                        project=project_key,
                        slug=r["slug"],
                        default_branch=None,
                    )
                )
                if len(repos) >= limit:
                    return repos
        return repos

    def list_merged_prs(
        self, repo: RepoDescriptor, since_iso: Optional[str] = None, limit: int = 100
    ) -> list[PRSummary]:
        url = self._api(f"/projects/{repo.project}/repos/{repo.slug}/pull-requests")
        results: list[PRSummary] = []
        for v in self._paginate(
            url,
            params={"state": "MERGED", "order": "NEWEST"},
            limit_total=limit * 5,  # over-fetch, we'll filter by date
        ):
            merged_at_ms = v.get("closedDate") or v.get("updatedDate")
            merged_at = _ms_to_iso(merged_at_ms) if merged_at_ms else None
            if since_iso and merged_at and merged_at < since_iso:
                break  # pages ordered newest-first
            results.append(
                PRSummary(
                    provider=self.name,
                    project=repo.project,
                    slug=repo.slug,
                    number=v["id"],
                    title=v.get("title", ""),
                    state=v.get("state", "MERGED"),
                    merged_at=merged_at,
                )
            )
            if len(results) >= limit:
                break
        return results

    def get_pr_bundle(
        self, summary: PRSummary
    ) -> tuple[PRMetadata, list[ChangedFile], list[ReviewComment]]:
        base = f"/projects/{summary.project}/repos/{summary.slug}/pull-requests/{summary.number}"
        # PR details
        r = _request_with_retry(self.session, "GET", self._api(base))
        if r.status_code >= 400:
            raise ProviderError(f"bitbucket PR details {r.status_code}: {r.text[:300]}")
        pr = r.json()

        metadata = PRMetadata(
            pr_id=f"bitbucket:{summary.project}/{summary.slug}!{summary.number}",
            provider=self.name,
            project=summary.project,
            repository=summary.slug,
            number=summary.number,
            title=pr.get("title", ""),
            description=pr.get("description", "") or "",
            author=(pr.get("author", {}).get("user", {}) or {}).get("name", "unknown"),
            state=pr.get("state", "MERGED"),
            created_at=_ms_to_iso(pr.get("createdDate")) or "",
            merged_at=_ms_to_iso(pr.get("closedDate")),
            url=(pr.get("links", {}).get("self", [{}]) or [{}])[0].get("href", ""),
        )

        # Changed files
        changes_url = self._api(f"{base}/changes")
        files: list[ChangedFile] = []
        for v in self._paginate(changes_url, limit_total=2000):
            path = ((v.get("path") or {}).get("toString")) or v.get("path", {}).get("name")
            if not path:
                continue
            # Bitbucket Server doesn't report per-file line stats on /changes.
            # We'll fetch the unified diff once below for line counts.
            files.append(
                ChangedFile(
                    path=path,
                    is_binary=bool(v.get("binary")),
                    status=(v.get("type") or "").lower() or None,
                )
            )

        # Enrich with added/removed lines via diff
        _fill_bitbucket_line_stats(self.session, self._api(f"{base}/diff"), files)

        # Review comments via activities feed
        activities_url = self._api(f"{base}/activities")
        comments: list[ReviewComment] = []
        file_cache: dict[tuple[str, str], Optional[str]] = {}
        for v in self._paginate(activities_url, limit_total=2000):
            if v.get("action") != "COMMENTED":
                continue
            c = v.get("comment") or {}
            anchor = v.get("commentAnchor") or {}
            file_path = anchor.get("path")
            line = anchor.get("line")
            to_hash = anchor.get("toHash")
            commented_context: Optional[str] = None
            if file_path and line and to_hash:
                cache_key = (file_path, to_hash)
                if cache_key not in file_cache:
                    file_cache[cache_key] = self._fetch_bitbucket_file_at(
                        summary.project, summary.slug, file_path, to_hash
                    )
                blob = file_cache[cache_key]
                if blob:
                    commented_context = _slice_around(blob, int(line))
            comments.append(
                ReviewComment(
                    comment_id=str(c.get("id", "")),
                    author=(c.get("author") or {}).get("name", "unknown"),
                    file=file_path,
                    line_start=line,
                    line_end=line,
                    text=c.get("text", ""),
                    severity_label=None,  # Bitbucket comments don't carry severity
                    created_at=_ms_to_iso(c.get("createdDate")),
                    commented_context=commented_context,
                    commented_commit=to_hash if commented_context else None,
                )
            )

        return metadata, files, comments

    def _fetch_bitbucket_file_at(
        self, project: str, slug: str, file_path: str, sha: str
    ) -> Optional[str]:
        """GET /projects/{key}/repos/{slug}/raw/{path}?at={sha}. Best-effort.

        Note: Bitbucket Server `raw` endpoint sits under /projects/.../raw/{path}
        (NOT under /rest/api). Build URL relative to base_url, not via _api.
        """
        from urllib.parse import quote

        # Path segments are slash-separated; quote each segment to preserve them.
        path_quoted = "/".join(quote(seg, safe="") for seg in file_path.split("/"))
        url = (
            f"{self.base_url}/projects/{project}/repos/{slug}/raw/{path_quoted}"
        )
        try:
            r = _request_with_retry(self.session, "GET", url, params={"at": sha})
        except ProviderError:
            return None
        if r.status_code >= 400:
            return None
        try:
            return r.text
        except Exception:
            return None


def _fill_bitbucket_line_stats(
    session: requests.Session, diff_url: str, files: list[ChangedFile]
) -> None:
    """Parse unified diff to compute added/removed lines per file AND store the text.

    Bitbucket Server returns a JSON doc with `hunks.segments.lines` — we both count them
    and reconstruct a unified-diff-style text per file so jurors can read it.
    """
    # Fetch the full diff WITH context (contextLines=3 is enough for jurors).
    r = _request_with_retry(
        session, "GET", diff_url, params={"withComments": "false", "contextLines": 3}
    )
    if r.status_code >= 400:
        return  # best-effort
    try:
        payload = r.json()
    except ValueError:
        return
    by_path: dict[str, ChangedFile] = {f.path: f for f in files}
    for d in payload.get("diffs", []):
        dst_path = (d.get("destination") or {}).get("toString") or (d.get("source") or {}).get(
            "toString"
        )
        if not dst_path or dst_path not in by_path:
            continue
        added = 0
        removed = 0
        diff_lines: list[str] = []
        for hunk in d.get("hunks", []) or []:
            src_line = hunk.get("sourceLine", 1)
            src_span = hunk.get("sourceSpan", 0)
            dst_line = hunk.get("destinationLine", 1)
            dst_span = hunk.get("destinationSpan", 0)
            diff_lines.append(f"@@ -{src_line},{src_span} +{dst_line},{dst_span} @@")
            for seg in hunk.get("segments", []) or []:
                stype = seg.get("type")
                prefix = "+" if stype == "ADDED" else "-" if stype == "REMOVED" else " "
                for ln in seg.get("lines", []) or []:
                    content = ln.get("line", "")
                    diff_lines.append(f"{prefix}{content}")
                    if stype == "ADDED":
                        added += 1
                    elif stype == "REMOVED":
                        removed += 1
        by_path[dst_path].added_lines = added
        by_path[dst_path].removed_lines = removed
        if diff_lines and not by_path[dst_path].is_binary:
            by_path[dst_path].diff = "\n".join(diff_lines)


def _ms_to_iso(ms: Optional[int]) -> Optional[str]:
    if ms is None:
        return None
    import datetime

    return datetime.datetime.utcfromtimestamp(ms / 1000).isoformat() + "Z"


def _slice_around(text: str, line_no: int, window: int = 20) -> str:
    """Return a ±window-line snippet centered on `line_no` (1-based) with line numbers.

    Each output line is prefixed `NNNN | <content>` so the LLM can refer to lines.
    """
    if not text or line_no <= 0:
        return ""
    lines = text.splitlines()
    n = len(lines)
    lo = max(0, line_no - 1 - window)
    hi = min(n, line_no - 1 + window + 1)
    out: list[str] = []
    pad = max(4, len(str(hi)))
    for i in range(lo, hi):
        marker = " >> " if (i + 1) == line_no else "    "
        out.append(f"{str(i+1).rjust(pad)} |{marker}{lines[i]}")
    return "\n".join(out)


# ---------- GitLab v4 ----------


class GitLabProvider(Provider):
    name = "gitlab"

    def __init__(self, base_url: str, token: str, verify_tls: bool = True):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.verify = verify_tls
        self.session.headers.update(
            {"PRIVATE-TOKEN": token, "Accept": "application/json"}
        )

    def _api(self, path: str) -> str:
        return f"{self.base_url}/api/v4{path}"

    def _paginate(
        self, url: str, params: Optional[dict] = None, limit_total: int = 500
    ) -> Iterator[dict]:
        page = 1
        per_page = 100
        params = dict(params or {})
        total = 0
        while True:
            params.update({"page": page, "per_page": per_page})
            r = _request_with_retry(self.session, "GET", url, params=params)
            if r.status_code >= 400:
                raise ProviderError(f"gitlab {r.status_code}: {r.text[:300]}")
            items = r.json() or []
            if not isinstance(items, list):
                return
            for item in items:
                yield item
                total += 1
                if total >= limit_total:
                    return
            if len(items) < per_page:
                return
            page += 1

    def list_repositories(self, limit: int = 500) -> list[RepoDescriptor]:
        """List projects the token can see (not archived, with MRs enabled)."""
        repos: list[RepoDescriptor] = []
        params = {
            "membership": "true",
            "archived": "false",
            "order_by": "last_activity_at",
            "sort": "desc",
            "simple": "true",
        }
        for p in self._paginate(self._api("/projects"), params=params, limit_total=limit):
            namespace = (p.get("namespace") or {}).get("full_path") or p.get("path_with_namespace", "").rsplit("/", 1)[0]
            repos.append(
                RepoDescriptor(
                    provider=self.name,
                    project=str(p["id"]),  # numeric id is stable for subsequent API calls
                    slug=p.get("path", ""),
                    default_branch=p.get("default_branch"),
                    last_pushed_at=p.get("last_activity_at"),
                )
            )
            if len(repos) >= limit:
                break
        return repos

    def list_merged_prs(
        self, repo: RepoDescriptor, since_iso: Optional[str] = None, limit: int = 100
    ) -> list[PRSummary]:
        url = self._api(f"/projects/{repo.project}/merge_requests")
        params: dict[str, Any] = {"state": "merged", "order_by": "updated_at", "sort": "desc"}
        if since_iso:
            params["updated_after"] = since_iso
        results: list[PRSummary] = []
        for mr in self._paginate(url, params=params, limit_total=limit * 2):
            results.append(
                PRSummary(
                    provider=self.name,
                    project=repo.project,
                    slug=repo.slug,
                    number=mr["iid"],
                    title=mr.get("title", ""),
                    state=mr.get("state", "merged"),
                    merged_at=mr.get("merged_at"),
                )
            )
            if len(results) >= limit:
                break
        return results

    def get_pr_bundle(
        self, summary: PRSummary
    ) -> tuple[PRMetadata, list[ChangedFile], list[ReviewComment]]:
        base = f"/projects/{summary.project}/merge_requests/{summary.number}"
        r = _request_with_retry(self.session, "GET", self._api(base))
        if r.status_code >= 400:
            raise ProviderError(f"gitlab MR details {r.status_code}: {r.text[:300]}")
        mr = r.json()

        metadata = PRMetadata(
            pr_id=f"gitlab:{summary.project}/{summary.slug}!{summary.number}",
            provider=self.name,
            project=summary.project,
            repository=summary.slug,
            number=summary.number,
            title=mr.get("title", ""),
            description=mr.get("description", "") or "",
            author=(mr.get("author") or {}).get("username", "unknown"),
            state=mr.get("state", "merged"),
            created_at=mr.get("created_at", ""),
            merged_at=mr.get("merged_at"),
            url=mr.get("web_url", ""),
        )

        # Changes (diffs) — GitLab provides line counts in the changes payload.
        changes_url = self._api(f"{base}/changes")
        r2 = _request_with_retry(self.session, "GET", changes_url)
        files: list[ChangedFile] = []
        if r2.status_code < 400:
            payload = r2.json()
            for ch in payload.get("changes", []) or []:
                path = ch.get("new_path") or ch.get("old_path") or ""
                diff_text = ch.get("diff", "") or ""
                added, removed = _count_diff_lines(diff_text)
                is_binary = (diff_text == "" and bool(ch.get("new_path")))
                files.append(
                    ChangedFile(
                        path=path,
                        added_lines=added,
                        removed_lines=removed,
                        is_binary=is_binary,
                        status=_gitlab_status(ch),
                        diff=diff_text if not is_binary else None,
                    )
                )

        # Review comments — notes endpoint returns both user comments and system notes.
        notes_url = self._api(f"{base}/notes")
        comments: list[ReviewComment] = []
        # cache file-at-sha lookups within a PR so we don't refetch the same file
        file_cache: dict[tuple[str, str], Optional[str]] = {}
        for n in self._paginate(notes_url, params={"sort": "asc"}, limit_total=2000):
            if n.get("system"):
                continue
            pos = n.get("position") or {}
            line = pos.get("new_line") or pos.get("old_line")
            file_path = pos.get("new_path") or pos.get("old_path")
            head_sha = pos.get("head_sha")
            commented_context: Optional[str] = None
            if file_path and line and head_sha:
                cache_key = (file_path, head_sha)
                if cache_key not in file_cache:
                    file_cache[cache_key] = self._fetch_gitlab_file_at(
                        summary.project, file_path, head_sha
                    )
                blob = file_cache[cache_key]
                if blob:
                    commented_context = _slice_around(blob, int(line))
            comments.append(
                ReviewComment(
                    comment_id=str(n.get("id", "")),
                    author=(n.get("author") or {}).get("username", "unknown"),
                    file=file_path,
                    line_start=line,
                    line_end=line,
                    text=n.get("body", ""),
                    severity_label=None,
                    created_at=n.get("created_at"),
                    commented_context=commented_context,
                    commented_commit=head_sha if commented_context else None,
                )
            )

        return metadata, files, comments

    def _fetch_gitlab_file_at(
        self, project: str, file_path: str, sha: str
    ) -> Optional[str]:
        """GET /projects/{id}/repository/files/{path}/raw?ref={sha}. Best-effort."""
        from urllib.parse import quote

        encoded = quote(file_path, safe="")
        url = self._api(f"/projects/{project}/repository/files/{encoded}/raw")
        try:
            r = _request_with_retry(self.session, "GET", url, params={"ref": sha})
        except ProviderError:
            return None
        if r.status_code >= 400:
            return None
        try:
            return r.text
        except Exception:
            return None


def _count_diff_lines(unified_diff: str) -> tuple[int, int]:
    added = removed = 0
    for line in unified_diff.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed


def _gitlab_status(change: dict) -> Optional[str]:
    if change.get("new_file"):
        return "added"
    if change.get("deleted_file"):
        return "removed"
    if change.get("renamed_file"):
        return "renamed"
    return "modified"
