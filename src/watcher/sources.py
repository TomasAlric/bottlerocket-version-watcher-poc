"""Collect public release metadata and adapt explicitly supplied AWS clients."""

import json
import math
import re
import ssl
import time
from datetime import UTC, datetime, timedelta
from http.client import IncompleteRead
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from semver import Version

from .matrix import ssm_parameter

_API_ROOT = "https://api.github.com/repos/bottlerocket-os/bottlerocket"
RELEASES_API = _API_ROOT + "/releases"
VARIANTS_API = _API_ROOT + "/contents/variants"
_COMMITS_API = _API_ROOT + "/commits/"
_RELEASE_PATHS = {
    urlsplit(RELEASES_API).path,
    "/repositories/179385712/releases",  # The same repository's canonical pagination route.
}
_MAX_PAGE_BYTES = 16 * 1024 * 1024


class DiscoveryError(RuntimeError):
    """The release collection cannot be used as a complete snapshot."""

    def __init__(self, kind, message):
        self.kind = kind
        super().__init__(message)


class _NoRedirect(HTTPRedirectHandler):
    # Authorization belongs to the official, explicitly checked endpoint.
    def redirect_request(self, *args, **kwargs):
        return None


def _utc(value):
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(parsed, datetime) or parsed.utcoffset() is None:
        raise ValueError("Expected a timestamp with timezone")
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def normalize_releases(rows):
    """Filter GitHub records and sort stable tags by SemVer precedence."""
    if not isinstance(rows, list):
        raise DiscoveryError("INVALID_RESPONSE", "Release collection is not an array")
    by_version = {}
    release_ids = set()
    for item in rows:
        if not isinstance(item, dict) or any(type(item.get(flag)) is not bool for flag in ("draft", "prerelease")):
            raise DiscoveryError("INVALID_RESPONSE", "Release record is missing publication flags")
        if item["draft"] or item["prerelease"]:
            continue
        tag = item.get("tag_name")
        if not isinstance(tag, str):
            raise DiscoveryError("INVALID_RESPONSE", "Release record is missing its tag")
        try:
            parsed = Version.parse(tag.removeprefix("v"))
        except ValueError:
            continue
        if parsed.prerelease is not None:
            continue
        try:
            published_at = _utc(item.get("published_at"))
            url = item["html_url"]
            location = urlsplit(url)
            release_id = item["id"]
            if type(release_id) is not int or release_id < 1 or location.scheme != "https" or not location.hostname:
                raise ValueError
        except (AttributeError, KeyError, TypeError, ValueError):
            raise DiscoveryError("INVALID_RESPONSE", "Stable release metadata is incomplete") from None
        version = str(parsed)
        if version in by_version or release_id in release_ids:
            raise DiscoveryError("INVALID_RESPONSE", "Release pages contain duplicate release identities")
        release_ids.add(release_id)
        by_version[version] = {
            "version": version, "tag": tag, "release_id": release_id, "url": url, "published_at": published_at,
        }
    if not by_version:
        raise DiscoveryError("EMPTY_COLLECTION", "GitHub returned no stable Bottlerocket releases")
    # Build metadata does not affect precedence. Use the full version as a deterministic tie breaker.
    return sorted(by_version.values(), key=lambda item: (Version.parse(item["version"]), item["version"]), reverse=True)


def _next_page(link):
    if not link:
        return None
    links = [re.fullmatch(r'\s*<([^>]+)>\s*;\s*rel="([^"]+)"\s*', part) for part in link.split(",")]
    if any(match is None for match in links):
        raise DiscoveryError("INVALID_PAGINATION", "GitHub returned an unreadable pagination header")
    next_urls = [match[1] for match in links if "next" in match[2].split()]
    if not next_urls:
        return None
    if len(next_urls) != 1:
        raise DiscoveryError("INVALID_PAGINATION", "GitHub returned multiple next pages")
    url = next_urls[0]
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.netloc != "api.github.com"
                or parsed.path not in _RELEASE_PATHS or not parsed.query or parsed.fragment):
            raise ValueError
    except ValueError:
        raise DiscoveryError("INVALID_PAGINATION", "Next page is outside the official release endpoint") from None
    return url


def _http_failure(error, attempt, clock):
    headers = error.headers or {}
    retry_after = headers.get("Retry-After")
    exhausted = headers.get("X-RateLimit-Remaining") == "0"
    secondary = False
    if error.code == 403 and not retry_after and not exhausted:
        try:
            secondary = b"rate limit" in error.read(4096).lower()
        except (OSError, IncompleteRead):
            pass
    if error.code == 429 or (error.code == 403 and (retry_after or exhausted or secondary)):
        delays = []
        try:
            if exhausted:
                delays.append(max(0, math.ceil(int(headers["X-RateLimit-Reset"]) - clock())))
            if retry_after:
                delays.append(max(0, int(retry_after)))
        except (KeyError, ValueError):
            return "RATE_LIMIT", None
        return "RATE_LIMIT", max(delays, default=60 * 2**attempt)
    if error.code == 401:
        return "CREDENTIALS", None
    if error.code == 403:
        return "ACCESS_DENIED", None
    if error.code == 404:
        return "NOT_FOUND", None
    if error.code in (408, 500, 502, 503, 504):
        return ("TIMEOUT" if error.code == 408 else "TRANSIENT"), 2**attempt
    return "HTTP_ERROR", None


def _get_page(url, headers, *, opener, sleep, clock):
    for attempt in range(3):
        try:
            with opener(Request(url, headers=headers), timeout=10) as response:
                payload = response.read(_MAX_PAGE_BYTES + 1)
                if len(payload) > _MAX_PAGE_BYTES:
                    raise DiscoveryError("INVALID_RESPONSE", "GitHub release page exceeded the size limit")
                records = json.loads(payload)
                next_page = _next_page(response.headers.get("Link"))
                return records, next_page
        except HTTPError as error:
            try:
                kind, delay = _http_failure(error, attempt, clock)
            finally:
                error.close()
        except (OSError, IncompleteRead) as error:
            cause = getattr(error, "reason", error)
            if isinstance(cause, ssl.SSLCertVerificationError):
                kind, delay = "TLS_TRUST", None
            else:
                kind = "TIMEOUT" if isinstance(cause, TimeoutError) else "TRANSPORT_ERROR"
                delay = 2**attempt
        except (UnicodeError, json.JSONDecodeError):
            raise DiscoveryError("INVALID_RESPONSE", "GitHub release page is not valid JSON") from None
        if attempt == 2 or delay is None or delay > 60:
            raise DiscoveryError(kind, f"GitHub release collection stopped ({kind})") from None
        sleep(delay)


def _github_headers(token):
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "bottlerocket-version-watcher",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def discover_releases(token=None, *, opener=None, sleep=time.sleep, clock=time.time):
    """Return the complete official snapshot or fail before returning any records."""
    open_response = opener if opener is not None else build_opener(_NoRedirect()).open
    headers = _github_headers(token)
    url = RELEASES_API + "?per_page=100"
    pages = set()
    rows = []
    while url:
        if url in pages or len(pages) >= 20:
            raise DiscoveryError("INVALID_PAGINATION", "GitHub pagination repeated or exceeded the page limit")
        pages.add(url)
        page, url = _get_page(url, headers, opener=open_response, sleep=sleep, clock=clock)
        if not isinstance(page, list):
            raise DiscoveryError("INVALID_RESPONSE", "GitHub release page is not an array")
        if not page:
            raise DiscoveryError("EMPTY_COLLECTION", "GitHub returned an empty release page")
        rows.extend(page)
    versions = normalize_releases(rows)
    for release in versions:
        location = urlsplit(release["url"])
        expected_path = f'/bottlerocket-os/bottlerocket/releases/tag/{release["tag"]}'
        if (location.netloc != "github.com" or unquote(location.path) != expected_path
                or location.query or location.fragment):
            raise DiscoveryError("INVALID_RESPONSE", "Release URL does not identify the official tag")
    return versions


def discover_variants(releases, token=None, *, opener=None, sleep=time.sleep, clock=time.time):
    """Collect available variant directories at the selected upstream tags."""
    open_response = opener if opener is not None else build_opener(_NoRedirect()).open
    headers = _github_headers(token)
    evidence = {}
    for release in releases:
        tag = release["tag"]
        try:
            parsed = Version.parse(tag.removeprefix("v"))
            if str(parsed) != release["version"] or parsed.prerelease is not None:
                raise ValueError
        except (AttributeError, TypeError, ValueError):
            raise DiscoveryError("INVALID_RESPONSE", "Variant discovery requires a stable release tag") from None
        tag_source = _COMMITS_API + quote(f"refs/tags/{tag}", safe="")
        url = tag_source
        try:
            resolved, pagination = _get_page(tag_source, headers, opener=open_response, sleep=sleep, clock=clock)
            commit = resolved.get("sha") if isinstance(resolved, dict) else None
            if pagination or not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
                raise DiscoveryError("INVALID_RESPONSE", "GitHub did not resolve the release tag to a commit")
            url = VARIANTS_API + "?" + urlencode({"ref": commit})
            entries, next_page = _get_page(url, headers, opener=open_response, sleep=sleep, clock=clock)
        except DiscoveryError as error:
            if error.kind != "NOT_FOUND":
                raise
            # The Contents API cannot distinguish a missing historical directory from a missing tag.
            evidence[release["version"]] = {"source": url, "tag": tag, "status": "UNKNOWN"}
            continue
        if next_page or not isinstance(entries, list) or not 0 < len(entries) < 1000:
            raise DiscoveryError("INVALID_RESPONSE", "Official variant inventory is incomplete")
        variants = []
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("type"), str):
                raise DiscoveryError("INVALID_RESPONSE", "Malformed GitHub Contents entry")
            if entry["type"] == "dir":
                name = entry.get("name")
                if not isinstance(name, str) or entry.get("path") != f"variants/{name}" or "/" in name:
                    raise DiscoveryError("INVALID_RESPONSE", "Variant is outside the variants directory")
                variants.append(name)
        if not variants or len(set(variants)) != len(variants):
            raise DiscoveryError("INVALID_RESPONSE", "Official variant inventory is incomplete or duplicated")
        evidence[release["version"]] = {
            "source": url, "tag": tag, "tag_source": tag_source, "commit": commit,
            "status": "CONFIRMED", "variants": sorted(variants),
        }
    return evidence


def _aws_failure(error):
    # Botocore is optional. Read only the SDK's error code and never persist raw error bodies.
    response = getattr(error, "response", None)
    if isinstance(response, dict) and isinstance(response.get("Error"), dict):
        code = response["Error"].get("Code")
    else:
        code = type(error).__name__
    if code in {"NoCredentialsError", "PartialCredentialsError", "CredentialsError", "CredentialRetrievalError",
                "ExpiredToken", "ExpiredTokenException", "InvalidClientTokenId", "UnrecognizedClientException"}:
        return "NOT_EXECUTED", "CREDENTIALS_UNAVAILABLE"
    if code in {"AccessDenied", "AccessDeniedException", "UnauthorizedException", "UnauthorizedOperation", "ForbiddenException"}:
        return "NOT_EXECUTED", "ACCESS_DENIED"
    if code == "ParameterNotFound":
        return "PENDING", "PARAMETER_ABSENT"
    if isinstance(error, TimeoutError) or code in {"ConnectTimeoutError", "ReadTimeoutError", "RequestTimeout", "RequestTimeoutException"}:
        return "QUERY_ERROR", "TIMEOUT"
    if code in {"Throttling", "ThrottlingException", "TooManyRequestsException", "RequestLimitExceeded"}:
        return "QUERY_ERROR", "THROTTLED"
    return "QUERY_ERROR", "SERVICE_ERROR"


def eks_support(client, *, region, observed_at, freshness_hours=6):
    """Query STANDARD_SUPPORT using a caller-supplied, regional EKS client."""
    if freshness_hours <= 0:
        raise ValueError("Support evidence expiry must be positive")
    observed_at = _utc(observed_at)
    evidence = {
        "region": region, "source": "AWS EKS DescribeClusterVersions", "observed_at": observed_at,
        "versions": {}, "valid_until": None,
    }
    if client is None:
        return {**evidence, "status": "NOT_EXECUTED", "reason": "CREDENTIALS_UNAVAILABLE"}
    if getattr(getattr(client, "meta", None), "region_name", region) != region:
        raise ValueError("EKS client region differs from requested region")
    kwargs = {"versionStatus": "STANDARD_SUPPORT", "maxResults": 100}
    seen = set()
    versions = {}
    while True:
        try:
            page = client.describe_cluster_versions(**kwargs)
        except Exception as error:
            status, reason = _aws_failure(error)
            return {**evidence, "status": status, "reason": reason}
        try:
            records = page["clusterVersions"]
            if not isinstance(records, list):
                raise ValueError
            for item in records:
                version = item["clusterVersion"]
                status = item["versionStatus"]
                if not re.fullmatch(r"[1-9][0-9]*\.(0|[1-9][0-9]*)", version):
                    raise ValueError
                if status not in {"STANDARD_SUPPORT", "EXTENDED_SUPPORT", "UNSUPPORTED"} or version in versions:
                    raise ValueError
                record = {"status": status}
                for source, target in (
                    ("releaseDate", "release_date"), ("endOfStandardSupportDate", "end_of_standard_support"),
                    ("endOfExtendedSupportDate", "end_of_extended_support"),
                ):
                    if item.get(source) is not None:
                        record[target] = _utc(item[source])
                versions[version] = record
            token = page.get("nextToken")
            if token is None:
                break
            if not isinstance(token, str) or not token or token in seen or len(seen) >= 20:
                raise ValueError
            seen.add(token)
            kwargs["nextToken"] = token
        except (AttributeError, KeyError, TypeError, ValueError):
            return {**evidence, "status": "QUERY_ERROR", "reason": "INVALID_RESPONSE"}
    expiry = datetime.fromisoformat(observed_at) + timedelta(hours=freshness_hours)
    return {**evidence, "status": "CONFIRMED", "reason": None, "valid_until": _utc(expiry), "versions": versions}


def ami_availability(client, *, variant, architecture, version, region, observed_at):
    """Resolve one exact version through a caller-supplied, regional SSM client."""
    parameter = ssm_parameter(variant, architecture, version)
    evidence = {
        "source": "AWS SSM GetParameter", "observed_at": _utc(observed_at), "region": region, "parameter": parameter,
        "ami_id": None, "parameter_version": None,
    }
    if client is None:
        return {**evidence, "status": "NOT_EXECUTED", "reason": "CREDENTIALS_UNAVAILABLE"}
    if getattr(getattr(client, "meta", None), "region_name", region) != region:
        raise ValueError("SSM client region differs from requested region")
    try:
        response = client.get_parameter(Name=parameter, WithDecryption=False)
    except Exception as error:
        status, reason = _aws_failure(error)
        return {**evidence, "status": status, "reason": reason}
    try:
        row = response["Parameter"]
        value, revision = row["Value"], row["Version"]
        if (row["Name"] != parameter or not re.fullmatch(r"ami-(?:[0-9a-f]{8}|[0-9a-f]{17})", value)
                or type(revision) is not int or revision < 1):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return {**evidence, "status": "QUERY_ERROR", "reason": "INVALID_RESPONSE"}
    return {**evidence, "status": "CONFIRMED", "reason": None, "ami_id": value, "parameter_version": revision}
