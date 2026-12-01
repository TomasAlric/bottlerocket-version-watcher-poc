"""Bounded GitHub REST operations for trusted, configured certification executors."""

import json
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import semver

from watcher.contracts import digest

from .evidence import MAX_ARCHIVE_BYTES, read_archive

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_REQUEST_BYTES = 64_000
DISPATCH_WINDOW = timedelta(minutes=15)
CLOCK_SKEW = timedelta(seconds=5)


class GitHubError(RuntimeError):
    """An HTTP failure or a transport failure with no conclusive response."""

    def __init__(self, status=None, retry_after=None):
        self.status = status
        self.retry_after = retry_after
        super().__init__(f"GitHub REST retornou HTTP {status}." if status is not None
                         else "GitHub REST sem resposta conclusiva.")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _segment(value):
    return quote(str(value), safe="")


def _id(value):
    if type(value) is not int or value < 1:
        raise ValueError("Identificador numérico inválido na resposta do GitHub.")
    return value


def _sha(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{40}", value):
        raise ValueError("Revisão inválida na resposta do GitHub.")
    return value


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Timestamp inválido na resposta do GitHub.")
    result = datetime.fromisoformat(value.removesuffix("Z") + "+00:00" if value.endswith("Z") else value)
    if result.utcoffset() != timedelta(0):
        raise ValueError("O timestamp deve estar em UTC.")
    return result


def _retry_after(headers):
    value = headers.get("Retry-After")
    if value:
        try:
            return max(0, int(value))
        except ValueError:
            try:
                return max(0, int(parsedate_to_datetime(value).timestamp() - time.time()) + 1)
            except (TypeError, ValueError, OverflowError):
                return 60
    if headers.get("X-RateLimit-Remaining") == "0":
        try:
            return max(0, int(headers["X-RateLimit-Reset"]) - int(time.time()) + 1)
        except (KeyError, ValueError):
            return 60
    return None


def _https(value):
    if not isinstance(value, str) or any(character.isspace() for character in value):
        raise ValueError("Esperado endereço HTTPS válido.")
    target = urlsplit(value)
    if (target.scheme != "https" or not target.hostname or target.username is not None
            or target.fragment):
        raise ValueError("Esperado endereço HTTPS válido.")
    return target


def _workflow_ref(executor):
    ref = executor["workflow_ref"]
    match = re.fullmatch(r"refs/(heads|tags)/([^\s]+)", ref)
    if not match:
        raise ValueError("Ref do workflow deve ser refs/heads/ ou refs/tags/.")
    return match.groups()


def _within_window(run, requested_at):
    requested = _timestamp(requested_at)
    created = _timestamp(run["created_at"])
    return requested - CLOCK_SKEW <= created <= requested + DISPATCH_WINDOW


def _read(response, maximum):
    raw = response.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("Resposta do GitHub acima do tamanho permitido.")
    return raw


class GitHub:
    def __init__(self, api_url, api_version, token, *, timeout=20, opener=None):
        uri = _https(api_url)
        if uri.query:
            raise ValueError("A URL da API GitHub deve ser uma base sem query.")
        self.api_url = api_url.rstrip("/")
        self.headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "containers-products-bottlerocket-watcher",
            "X-GitHub-Api-Version": api_version,
        }
        if token:
            self.headers["Authorization"] = f"Bearer {token}"
        self.timeout = timeout
        self.opener = opener or build_opener(_NoRedirect())
        web_host = "github.com" if uri.netloc == "api.github.com" else uri.netloc
        self.web_origin = f"https://{web_host}"
        self.module_snapshots = {}

    def _request(self, path, payload=None, *, binary=False):
        headers = dict(self.headers)
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
            headers["Content-Type"] = "application/json"
        request = Request(self.api_url + path, data=data, headers=headers)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                maximum = MAX_ARCHIVE_BYTES if binary else MAX_RESPONSE_BYTES
                raw = _read(response, maximum)
                return response.status, raw if binary or not raw else json.loads(raw)
        except HTTPError as error:
            with error:
                if binary and error.code == 302:
                    location = error.headers.get("Location")
                    return 200, self._download(location)
                retry = _retry_after(error.headers)
                if retry is None and (error.code == 429 or (
                    error.code == 403 and b"rate limit" in error.read(4096).lower()
                )):
                    retry = 60
                raise GitHubError(error.code, retry) from None
        except (TimeoutError, OSError, HTTPException, URLError, UnicodeError, json.JSONDecodeError):
            raise GitHubError() from None

    def _download(self, location):
        # Signed storage URL is retrieved from the artifact API and never gets the PAT.
        _https(location)
        request = Request(location, headers={"User-Agent": self.headers["User-Agent"]})
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                return _read(response, MAX_ARCHIVE_BYTES)
        except HTTPError as error:
            with error:
                raise GitHubError(error.code, _retry_after(error.headers)) from None
        except (TimeoutError, OSError, HTTPException, URLError):
            raise GitHubError() from None

    def _get(self, path):
        _, body = self._request(path)
        if not isinstance(body, dict):
            raise ValueError("Resposta REST GitHub inesperada.")
        return body

    def _pages(self, path, key, **params):
        # Filtered workflow runs have a documented upper bound of 1,000 rows.
        for page in range(1, 11):
            query = urlencode({**params, "page": page, "per_page": 100})
            body = self._get(f"{path}?{query}")
            rows = body.get(key)
            if not isinstance(rows, list):
                raise ValueError("Resposta paginada REST GitHub inesperada.")
            yield from rows
            if len(rows) < 100:
                return
        raise ValueError("Consulta de correlação GitHub excedeu o limite de paginação.")

    def _ref_sha(self, repository, kind, name):
        # The git ref route distinguishes tags from branches even when names coincide.
        ref = self._get(f"/repos/{repository}/git/ref/{kind}/{quote(name, safe='/')}")
        if ref.get("ref") != f"refs/{kind}/{name}":
            raise ValueError("Ref devolvida pelo GitHub difere do valor solicitado.")
        obj = ref["object"]
        for _ in range(8):
            sha = _sha(obj["sha"])
            if obj["type"] == "commit":
                return sha
            if obj["type"] != "tag" or kind != "tags":
                break
            obj = self._get(f"/repos/{repository}/git/tags/{sha}")["object"]
        raise ValueError("Ref GitHub não resolveu para um commit.")

    def resolve_executor(self, executor):
        repository = executor["repository"]
        workflow = executor["workflow"]
        repo = self._get(f"/repos/{repository}")
        info = self._get(f"/repos/{repository}/actions/workflows/{_segment(workflow)}")
        if (repo["full_name"].lower() != repository.lower() or info["state"] != "active"
                or info["path"] != f".github/workflows/{workflow}"):
            raise ValueError("Repositório ou workflow indisponível no executor.")
        kind, name = _workflow_ref(executor)
        workflow_sha = self._ref_sha(repository, kind, name)
        contents = self._get(f"/repos/{repository}/contents/{info['path']}?ref={workflow_sha}")
        if contents.get("path") != info["path"] or contents.get("type") != "file":
            raise ValueError("Workflow não está presente na revisão autorizada.")

        module_ref, module_sha = self._resolve_module(executor)
        snapshot = {key: value for key, value in executor.items() if key != "module_selection"}
        return {**snapshot, "workflow_sha": workflow_sha, "workflow_id": _id(info["id"]),
                "repository_id": _id(repo["id"]), "module_ref": module_ref, "module_sha": module_sha}

    def _resolve_module(self, executor):
        module = executor["module_repository"]
        selector = executor["module_selection"]
        key = (module.lower(), selector["strategy"], selector.get("tag"))
        if key in self.module_snapshots:
            return self.module_snapshots[key]
        path = "latest" if selector["strategy"] == "latest_stable" else "tags/" + _segment(selector["tag"])
        release = self._get(f"/repos/{module}/releases/{path}")
        tag = release["tag_name"]
        if (release["draft"] is not False or release["prerelease"] is not False
                or semver.Version.parse(tag.removeprefix("v")).prerelease is not None
                or selector.get("tag", tag) != tag):
            raise ValueError("A seleção de módulo precisa apontar para uma release SemVer estável.")
        snapshot = (tag, self._ref_sha(module, "tags", tag))
        self.module_snapshots[key] = snapshot
        return snapshot

    def dispatch(self, batch):
        executor = batch["executor"]
        repository, workflow_id = executor["repository"], _id(executor["workflow_id"])
        kind, ref = _workflow_ref(executor)
        if self._ref_sha(repository, kind, ref) != executor["workflow_sha"]:
            raise ValueError("A ref do workflow avançou depois do planejamento.")
        opposite = "tags" if kind == "heads" else "heads"
        try:
            self._ref_sha(repository, opposite, ref)
        except GitHubError as error:
            if error.status != 404:
                raise
        else:
            raise ValueError("A ref de dispatch coincide com nome de branch e tag.")
        data = json.dumps(batch, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if len(data.encode()) > MAX_REQUEST_BYTES:
            raise ValueError("A solicitação excede o tamanho permitido no dispatch GitHub.")
        try:
            status, body = self._request(f"/repos/{repository}/actions/workflows/{workflow_id}/dispatches",
                                         {"ref": ref, "inputs": {"request_json": data}})
            if status == 204:
                return None
            if status != 200 or not isinstance(body, dict):
                raise ValueError("Resposta inesperada ao dispatch")
            return _id(body.get("workflow_run_id"))
        except ValueError:
            # The POST could have created a run even if the response was malformed.
            raise GitHubError() from None

    def _matches(self, batch, run, requested_at):
        executor = batch["executor"]
        _, ref = _workflow_ref(executor)
        return (
            run.get("event") == "workflow_dispatch"
            and run.get("display_title") == f"Certification {batch['batch_id']}"
            and run.get("workflow_id") == executor["workflow_id"]
            and run.get("path") == f".github/workflows/{executor['workflow']}"
            and run.get("head_branch") == ref
            and run.get("head_sha") == executor["workflow_sha"]
            and run.get("repository", {}).get("id") == executor["repository_id"]
            and run.get("head_repository", {}).get("id") == executor["repository_id"]
            and _within_window(run, requested_at)
        )

    def _run_record(self, batch, run):
        repository = batch["executor"]["repository"]
        run_id, attempt = _id(run["id"]), _id(run["run_attempt"])
        expected_url = f"{self.web_origin}/{repository}/actions/runs/{run_id}"
        if run.get("html_url", "").lower() != expected_url.lower():
            raise ValueError("URL do run diverge do repositório autorizado.")
        return {
            "id": run_id, "run_attempt": attempt, "status": run["status"],
            "conclusion": run["conclusion"], "head_sha": run["head_sha"],
            "html_url": f"{expected_url}/attempts/{attempt}",
            "created_at": run["created_at"], "updated_at": run["updated_at"],
            "run_started_at": run.get("run_started_at") or run["created_at"],
        }

    def get_run(self, batch, run_id, requested_at):
        endpoint = f"/repos/{batch['executor']['repository']}/actions/runs/{_id(run_id)}"
        try:
            run = self._get(endpoint)
        except GitHubError as error:
            if error.status == 404:
                return None
            raise
        if run.get("id") != run_id or not self._matches(batch, run, requested_at):
            raise ValueError("O run devolvido não corresponde à identidade do dispatch.")
        return self._run_record(batch, run)

    def recover(self, batch, requested_at):
        executor = batch["executor"]
        repository, workflow_id = executor["repository"], _id(executor["workflow_id"])
        requested = _timestamp(requested_at)
        start = (requested - CLOCK_SKEW).strftime("%Y-%m-%dT%H:%M:%SZ")
        end = (requested + DISPATCH_WINDOW).strftime("%Y-%m-%dT%H:%M:%SZ")
        runs = self._pages(f"/repos/{repository}/actions/workflows/{workflow_id}/runs",
                           "workflow_runs", event="workflow_dispatch",
                           head_sha=executor["workflow_sha"], created=f"{start}..{end}")
        matches = [run for run in runs if self._matches(batch, run, requested_at)]
        if len(matches) > 1:
            admitted = self.admitted_run(batch, requested_at)
            if admitted is not None:
                return admitted
            raise ValueError("Mais de um run corresponde ao lote. Reconciliação ambígua.")
        return self._run_record(batch, matches[0]) if matches else None

    def admitted_run(self, batch, requested_at):
        """Resolve the one run allowed to enter runtime by the module adapter."""
        executor = batch["executor"]
        repository = executor["repository"]
        batch_id = batch["batch_id"]
        try:
            marker_sha = self._ref_sha(repository, "heads", f"certification-admission/{batch_id}")
            commit = self._get(f"/repos/{repository}/git/commits/{marker_sha}")
        except GitHubError as error:
            if error.status == 404:
                return None
            raise
        try:
            admission = json.loads(commit["message"])
            if (commit["sha"] != marker_sha or [parent["sha"] for parent in commit["parents"]]
                    != [executor["workflow_sha"]]
                    or set(admission) != {"batch_id", "request_digest", "run_id", "run_attempt"}
                    or admission["batch_id"] != batch_id or admission["request_digest"] != digest(batch)):
                raise ValueError
            run_id, attempt = _id(admission["run_id"]), _id(admission["run_attempt"])
            if attempt != 1:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise ValueError("Marcador de admissão incompatível com a solicitação.") from None
        try:
            run = self._get(f"/repos/{repository}/actions/runs/{run_id}/attempts/{attempt}")
        except GitHubError as error:
            if error.status == 404:
                return None
            raise
        if not _within_window(run, requested_at):
            return None
        if run["id"] != run_id or run["run_attempt"] != attempt or not self._matches(batch, run, requested_at):
            raise ValueError("Run admitido diverge da solicitação.")
        return self._run_record(batch, run)

    def collect(self, batch, run):
        if run["status"] != "completed":
            return None
        executor = batch["executor"]
        repository = executor["repository"]
        run_id, attempt = _id(run["id"]), _id(run["run_attempt"])
        base = f"/repos/{repository}/actions"
        try:
            attempt_run = self._get(f"{base}/runs/{run_id}/attempts/{attempt}")
        except GitHubError as error:
            if error.status == 404:
                return None
            raise
        if (attempt_run["id"] != run_id or attempt_run["run_attempt"] != attempt
                or not self._matches(batch, attempt_run, run["created_at"])):
            raise ValueError("Metadados da tentativa divergem do run associado.")
        if attempt_run["status"] != "completed":
            return None
        run = self._run_record(batch, attempt_run)
        name = f"certification-result-{batch['batch_id']}-{attempt}"
        rows = self._pages(f"{base}/runs/{run_id}/artifacts", "artifacts", name=name)
        matches = [row for row in rows if row.get("name") == name and row.get("expired") is False]
        if not matches:
            return None
        if len(matches) != 1:
            raise ValueError("Mais de um artefato encontrado para a mesma tentativa.")
        artifact_id = _id(matches[0]["id"])
        try:
            artifact = self._get(f"{base}/artifacts/{artifact_id}")
            workflow = artifact.get("workflow_run") or {}
            _, ref = _workflow_ref(executor)
            if (artifact["id"] != artifact_id or artifact["name"] != name
                    or workflow.get("id") != run_id or workflow.get("head_branch") != ref
                    or workflow.get("head_sha") != executor["workflow_sha"]
                    or workflow.get("repository_id") != executor["repository_id"]
                    or workflow.get("head_repository_id") != executor["repository_id"]):
                raise ValueError("Proveniência do artefato diverge da execução autorizada.")
            if artifact["expired"]:
                return None
            size = artifact["size_in_bytes"]
            if type(size) is not int or not 0 < size <= MAX_ARCHIVE_BYTES:
                raise ValueError("Artefato excede o limite de tamanho permitido.")
            if _timestamp(artifact["created_at"]) < _timestamp(run["run_started_at"]) - CLOCK_SKEW:
                raise ValueError("Artefato anterior ao início da tentativa observada.")
            _, raw = self._request(f"{base}/artifacts/{artifact_id}/zip", binary=True)
        except GitHubError as error:
            if error.status in (404, 410):
                return None
            raise
        if len(raw) != size:
            raise ValueError("Tamanho do arquivo baixado diverge dos metadados GitHub.")
        artifact_digest, result = read_archive(raw, artifact.get("digest"), batch, run)
        return {"artifact_id": artifact_id, "artifact_digest": artifact_digest, "result": result}
