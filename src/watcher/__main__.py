"""Local and GitHub Actions entry point."""
import argparse
import base64
import copy
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .aws import AwsCli, REGION, collect_observations, verify_role
from .contracts import ContractError, digest
from .matrix import load_policy
from .reconcile import LIVE_MODES, empty_state, reconcile, validate_state
from .sources import (
    DiscoveryError, RELEASES_API, discover_releases, discover_variants, normalize_releases,
)

ROOT = Path(__file__).resolve().parents[2]
STATE_REF = "refs/heads/watcher-state"
STATE_FILE = "catalog.json"
CERTIFICATION_FILE = "certification.json"
MAX_STATE_BYTES = 12 * 1024 * 1024
AWS_EVIDENCE = "aws-evidence.json"


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def git(*args, directory=ROOT, author=None, token=None, check=True):
    environment = os.environ.copy()
    if author:
        environment.update({
            "GIT_AUTHOR_NAME": "github-actions[bot]",
            "GIT_AUTHOR_EMAIL": "41898282+github-actions[bot]@users.noreply.github.com",
            "GIT_COMMITTER_NAME": "github-actions[bot]",
            "GIT_COMMITTER_EMAIL": "41898282+github-actions[bot]@users.noreply.github.com",
        })
    if token:
        remote = git("remote", "get-url", "origin", directory=directory).stdout.decode().strip()
        endpoint = urlsplit(remote)
        if endpoint.scheme != "https" or not endpoint.hostname or endpoint.username is not None:
            raise ValueError("Authenticated state writes require an HTTPS origin")
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        environment.update({
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"http.https://{endpoint.netloc}/.extraheader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
        })
    return subprocess.run(
        ["git", *args], cwd=directory, env=environment, capture_output=True, check=check,
    )


def state_head(directory, ref, token=None):
    remote = git("ls-remote", "--exit-code", "origin", ref, directory=directory, token=token, check=False)
    if remote.returncode == 2:
        return None
    remote.check_returncode()
    git("fetch", "--quiet", "--no-tags", "--depth=1", "origin", ref, directory=directory, token=token)
    head = git("rev-parse", "FETCH_HEAD", directory=directory).stdout.decode().strip()
    tree = git("ls-tree", "-r", "--full-tree", head, directory=directory).stdout.splitlines()
    names = set()
    for line in tree:
        match = re.fullmatch(rb"100644 blob [0-9a-f]{40}\t(catalog|certification)\.json", line)
        if not match:
            raise ValueError("State branch contains an unexpected file")
        names.add(match[1])
    if b"catalog" not in names:
        raise ValueError("State branch is missing catalog.json")
    return head


def read_document(directory, head, name, default):
    if not head:
        return default
    size = git("cat-file", "-s", f"{head}:{name}", directory=directory, check=False)
    if size.returncode:
        return default
    if int(size.stdout) > MAX_STATE_BYTES:
        raise ValueError(f"{name} exceeds the supported state size")
    return json.loads(git("show", f"{head}:{name}", directory=directory).stdout)


def read_state(directory, *, ref=STATE_REF, token=None):
    head = state_head(directory, ref, token)
    catalog = read_document(directory, head, STATE_FILE, empty_state("public-live"))
    validate_state(catalog, "public-live")
    return head, catalog


def update_document(directory, name, read, update, *, write, token, ref, max_attempts=3):
    """Recompute only a local transformation after a non-fast-forward race."""
    for attempt in range(1, max_attempts + 1):
        head, previous = read()
        next_state = update(copy.deepcopy(previous))
        if not write or next_state == previous:
            return previous, next_state, head, False

        git("read-tree", head or "--empty", directory=directory)
        if not head and name != STATE_FILE:
            write_json(directory / STATE_FILE, empty_state("public-live"))
            git("add", "--", STATE_FILE, directory=directory)
        write_json(directory / name, next_state)
        if (directory / name).stat().st_size > MAX_STATE_BYTES:
            raise ValueError(f"Updated {name} exceeds the supported state size")
        git("add", "--", name, directory=directory)
        tree = git("write-tree", directory=directory).stdout.decode().strip()
        commit = git("commit-tree", tree, *(["-p", head] if head else []),
                     "-m", f"Update {name}", directory=directory, author=True).stdout.decode().strip()
        pushed = git("push", "origin", f"{commit}:{ref}", directory=directory, token=token, check=False)
        if pushed.returncode == 0:
            return previous, next_state, commit, True
        if state_head(directory, ref, token) == head:
            raise ValueError("Git rejected the state update without a concurrent change")
        print(f"State advanced concurrently after attempt {attempt}. Reloading state.", file=sys.stderr)
    raise ValueError("State changed throughout all update attempts")


def update_remote(directory, update, *, write, token, max_attempts=3, ref=STATE_REF):
    return update_document(
        directory, STATE_FILE, lambda: read_state(directory, ref=ref, token=token), update,
        write=write, token=token, max_attempts=max_attempts, ref=ref,
    )


def hosted_repository():
    server = os.environ.get("GITHUB_SERVER_URL", "")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?", server) or not re.fullmatch(
        r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository
    ):
        raise ValueError("Expected GitHub server and repository context")
    return f"{server}/{repository}"


def trusted_context(control_branch):
    return (os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("GITHUB_REF") == f"refs/heads/{control_branch}"
            and os.environ.get("GITHUB_EVENT_NAME") in {"schedule", "workflow_dispatch"})

def provenance(policy, args):
    code = git("rev-parse", "HEAD").stdout.decode().strip()
    run_id = os.environ.get("GITHUB_RUN_ID")
    run_url = f"{hosted_repository()}/actions/runs/{run_id}" if run_id and run_id.isdigit() else None
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    if run_url and attempt.isdigit():
        run_url += f"/attempts/{attempt}"
    return {
        "source": RELEASES_API if args.mode in LIVE_MODES else "tests/fixtures/fixture.json",
        "mode": args.mode, "observed_at": utc_now(), "code_revision": code,
        "policy_revision": digest(policy), "run_url": run_url,
    }


def summarize(before, after, origin, *, head, committed, dry_run):
    rows = [entry["current"] for entry in after["combinations"].values() if entry["active"]]
    return {
        **origin,
        "dry_run": dry_run,
        "state_commit": head,
        "state_written": committed,
        "semantic_change": before != after,
        "window": [after["releases"][version]["release"] for version in after["window"]],
        "discovered": len(after["releases"]),
        "new_releases": sorted(after["releases"].keys() - before["releases"].keys()),
        "new_requests": len(after["requests"].keys() - before["requests"].keys()),
        "new_events": len(after["events"].keys() - before["events"].keys()),
        "eligibility": Counter(row["eligibility"]["status"] for row in rows),
        "availability": Counter(row["availability"]["status"] for row in rows),
        "certification": Counter(row["certification"] for row in rows),
        "aws_live": "CONFIRMED" if origin["mode"] == "aws-read-only" else "NOT_EXECUTED",
        "runtime_integration": "DEFERRED_TO_CORPORATE_VALIDATION",
    }


def export(output, state, report):
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / STATE_FILE, state)
    write_json(output / "run-summary.json", report)
    for record in state["requests"].values():
        request = record["request"]
        folder = output / "requests" / request["request_id"]
        folder.mkdir(parents=True, exist_ok=True)
        write_json(folder / "test-request.json", request)
        if record["result"] is not None:
            write_json(folder / "test-result.json", record["result"])
    if state["events"]:
        folder = output / "notifications"
        folder.mkdir(exist_ok=True)
        for event in state["events"].values():
            write_json(folder / f'{event["event_id"]}.json', event)


def write_summary(report):
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    data = json.dumps(report, indent=2, ensure_ascii=False)
    print(data)
    if summary:
        with Path(summary).open("a", encoding="utf-8") as file:
            file.write(f"## Containers Products · Bottlerocket Watcher\n\n```json\n{data}\n```\n")


def discovery(policy, origin, *, verify_ec2=True):
    # The official source is on GitHub.com. An enterprise installation token
    # belongs only to that instance and must stay out of upstream requests.
    token = os.environ.get("BOTTLEROCKET_UPSTREAM_TOKEN")
    if not token and os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/") == "https://api.github.com":
        token = os.environ.get("GH_TOKEN")
    releases = discover_releases(token)
    window = releases[:policy["window_size"]]
    evidence = {"release_variants": discover_variants(window, token)}
    if origin["mode"] == "aws-read-only":
        if any(row["status"] != "CONFIRMED" for row in evidence["release_variants"].values()):
            raise DiscoveryError("AWS_VARIANTS_INCOMPLETE", "Official release variant evidence is incomplete")
        allowed_regions = os.environ.get("WATCHER_AWS_ALLOWED_REGIONS", REGION).split()
        evidence = collect_observations(releases, policy, evidence, origin["observed_at"],
                                        verify_ec2=verify_ec2, allowed_regions=allowed_regions)
    return releases, evidence


def aws_summary(evidence):
    regional = {}
    for region, amis in evidence["amis"].items():
        versions = evidence["eks_support"][region]["versions"]
        regional[region] = {
            "region": region,
            "eks_standard_support": sorted(version for version, row in versions.items()
                                           if row["status"] == "STANDARD_SUPPORT"),
            "ssm_exact_parameters_queried": len(amis),
            "ssm_amis_discovered": sum(bool(row.get("discovered_ami_id")) for row in amis.values()),
            "ec2_amis_available": sum(row["status"] == "CONFIRMED" for row in amis.values()),
            "ami_observations": Counter(row["reason"] for row in amis.values()),
        }
    observations = next(iter(regional.values())) if len(regional) == 1 else {"regions": regional}
    return {"image_verification": evidence["image_verification"], **observations}


def load_collection(path, origin):
    if path.stat().st_size > MAX_STATE_BYTES:
        raise ValueError("AWS evidence exceeds the supported size")
    bundle = json.loads(path.read_text(encoding="utf-8"))
    collected = bundle["origin"]
    for key in ("mode", "code_revision", "policy_revision"):
        if origin[key] != collected[key]:
            raise ValueError("AWS evidence must match this run, code and policy")
    if (
        not origin["run_url"] or not collected["run_url"]
        or origin["run_url"].split("/attempts/")[0] != collected["run_url"].split("/attempts/")[0]
    ):
        raise ValueError("AWS evidence must come from this workflow run")
    age = datetime.fromisoformat(origin["observed_at"]) - datetime.fromisoformat(collected["observed_at"])
    if not 0 <= age.total_seconds() < 3600:
        raise ValueError("AWS evidence is outside the run freshness window")
    return collected, bundle["releases"], bundle["evidence"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("public-live", "fixture", "aws-read-only"), default="public-live")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--use-remote-state", action="store_true")
    parser.add_argument("--publish", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--retry-request-id")
    aws_input = parser.add_mutually_exclusive_group()
    aws_input.add_argument("--collect-aws", action="store_true", help=argparse.SUPPRESS)
    aws_input.add_argument("--aws-evidence", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--ssm-only", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    if args.output.exists():
        parser.error("Output directory must be new")
    if args.retry_request_id and not re.fullmatch(r"request-[0-9a-f]{64}", args.retry_request_id):
        parser.error("Retry must identify a request by its full ID")
    hosted = os.environ.get("GITHUB_ACTIONS") == "true"
    control_branch = os.environ.get("WATCHER_CONTROL_BRANCH") or "main"
    state_branch = os.environ.get("WATCHER_STATE_BRANCH") or "watcher-state"
    state_ref = f"refs/heads/{state_branch}"
    if state_branch == control_branch or git("check-ref-format", state_ref, check=False).returncode:
        parser.error("The state branch must be a valid ref distinct from the control branch")
    trusted = trusted_context(control_branch)
    if args.publish and (not args.use_remote_state or args.dry_run or args.mode not in LIVE_MODES
                        or not trusted or not os.environ.get("GH_TOKEN")):
        parser.error("Publication is restricted to the trusted hosted control-branch job")
    if (args.collect_aws or args.aws_evidence) and (args.mode != "aws-read-only" or not trusted):
        parser.error("AWS evidence transfer requires the trusted hosted control-branch workflow")
    if args.ssm_only and not args.collect_aws:
        parser.error("SSM-only reads require the hosted collection job")
    if args.collect_aws and (args.use_remote_state or args.retry_request_id):
        parser.error("AWS collection runs independently of the catalog")
    if hosted and args.mode == "aws-read-only" and not (args.collect_aws or args.aws_evidence):
        parser.error("Hosted AWS reconciliation requires evidence from the AWS job")
    if args.mode == "fixture" and args.use_remote_state:
        parser.error("Fixture cannot access the live state")

    policy = load_policy(ROOT / "config/watcher.json")
    origin = provenance(policy, args)
    suite = digest({
        str(path.relative_to(ROOT)): path.read_text(encoding="utf-8")
        for path in sorted([*(ROOT / "schemas" / f"{name}-v1.json"
                             for name in ("common", "notification", "test-request", "test-result")),
                            ROOT / "src/watcher/contracts.py"])
    })
    try:
        if args.mode == "fixture":
            fixture = json.loads((ROOT / "tests/fixtures/fixture.json").read_text())
            releases = normalize_releases(fixture["releases"])
            evidence = fixture["evidence"]
            as_of = fixture["as_of"]
        elif args.aws_evidence:
            origin, releases, evidence = load_collection(args.aws_evidence, origin)
            if args.publish and evidence.get("image_verification") != "SSM_AND_EC2":
                raise ValueError("Publication requires EC2-verified AWS evidence")
            as_of = origin["observed_at"]
        elif args.mode == "aws-read-only":
            if args.collect_aws:
                session = f'watcher-{os.environ["GITHUB_RUN_ID"]}-{os.environ["GITHUB_RUN_ATTEMPT"]}'
                verify_role(AwsCli(os.environ.get("AWS_REGION", REGION)), os.environ.get("EXPECTED_AWS_ROLE_ARN", ""), session)
            releases, evidence = discovery(policy, origin, verify_ec2=not args.ssm_only)
            as_of = origin["observed_at"]
            if args.collect_aws:
                args.output.mkdir(parents=True)
                write_json(args.output / AWS_EVIDENCE, {"origin": origin, "releases": releases, "evidence": evidence})
                write_summary({**origin, "sts_dedicated_role_verified": True, **aws_summary(evidence)})
                return 0

        if args.mode == "public-live":
            releases, evidence = discovery(policy, origin)
            as_of = origin["observed_at"]

        def update(catalog, retry_request_id=args.retry_request_id):
            return reconcile(
                catalog, releases, policy, origin, suite, evidence=evidence, as_of=as_of,
                retry_request_id=retry_request_id, simulate=args.mode == "fixture",
            )

        if args.use_remote_state:
            with tempfile.TemporaryDirectory(prefix="watcher-state-") as path:
                git("init", "--quiet", directory=path)
                remote = hosted_repository() + ".git" if hosted else git("remote", "get-url", "origin").stdout.decode().strip()
                git("remote", "add", "origin", remote, directory=path)
                previous, current, head, committed = update_remote(
                    Path(path), update, write=args.publish, token=os.environ.get("GH_TOKEN") if hosted else None,
                    ref=state_ref,
                )
        else:
            previous = empty_state(args.mode)
            if args.mode == "fixture" and args.retry_request_id:
                previous = update(previous, None)
            current, head, committed = update(previous), None, False

        report = summarize(previous, current, origin, head=head, committed=committed, dry_run=args.dry_run)
        if args.mode == "aws-read-only":
            report["aws_observations"] = aws_summary(evidence)
        export(args.output, current, report)
        write_summary(report)
    except (DiscoveryError, ContractError, ValueError, TypeError, KeyError, OSError, subprocess.CalledProcessError) as error:
        report = {**origin, "status": "FAILED", "error": str(error), "kind": getattr(error, "kind", type(error).__name__)}
        args.output.mkdir(parents=True, exist_ok=True)
        write_json(args.output / "run-summary.json", report)
        write_summary(report)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
