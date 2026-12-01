"""Project verified run results onto the complete planned certification matrix."""

from collections import Counter
from datetime import datetime

from teams_notifications.model import CLEANUP_STEPS, GATES, validate_campaign
from watcher.contracts import digest


def observe(observations):
    """An absent observation prevents an aggregate from appearing approved."""
    if not observations or all(obs is None for obs in observations):
        return None
    statuses = {obs["status"] if obs else "UNKNOWN" for obs in observations}
    for status in ("FAILED", "UNKNOWN", "PENDING", "NOT_RUN", "PASSED", "NOT_APPLICABLE"):
        if status in statuses:
            result = {"status": status}
            evidence = {obs.get("evidence_url") for obs in observations if obs and obs["status"] == status}
            if len(evidence) == 1 and None not in evidence:
                result["evidence_url"] = evidence.pop()
            return result
    raise ValueError("Estado de observação inválido.")


def retained(record, evidence_url):
    retention = record["retention"]
    return {"reason": retention["reason"][:80], "evidence_url": evidence_url or retention["evidence_url"]}


def consolidate_cleanup(verified, *, evidence_url):
    if not verified:
        return {"status": "UNKNOWN"}
    states = Counter(item["status"] if item else "UNKNOWN" for item in verified)
    status = next(state for state in ("FAILED", "UNKNOWN", "KEPT", "RECOVERED", "DESTROYED") if states[state])
    cleanup = {"status": status, "batch_summary": dict(sorted(states.items()))}
    for step in CLEANUP_STEPS:
        observed = observe([entry.get(step) if entry else None for entry in verified])
        if observed:
            cleanup[step] = observed

    for entry in verified:
        if entry and entry["status"] == "KEPT" and "retention" not in cleanup:
            cleanup["retention"] = retained(entry, evidence_url if states["KEPT"] > 1 else None)
            if states["KEPT"] > 1:
                cleanup["retention"]["reason"] = f"Retenção autorizada em {states['KEPT']} lotes."
        if entry and entry["status"] == "RECOVERED" and "recovery_evidence" not in cleanup:
            failure = entry.get("destroy", {}).get("evidence_url")
            recovery = next((entry[key]["evidence_url"] for key in ("janitor", "destroy_retry")
                             if entry.get(key, {}).get("status") == "PASSED" and "evidence_url" in entry[key]), None)
            if failure and recovery:
                cleanup["recovery_evidence"] = {"failure_url": failure, "recovery_url": recovery}

    inventories = [entry.get("residual_resources") if entry else None for entry in verified]
    if len(inventories) == 1 and inventories[0]:
        cleanup["residual_resources"] = inventories[0]
    # Multi-batch inventories may include the same physical resource. Report a
    # campaign count only when a consolidated inventory with unique IDs exists.
    return cleanup


def run_link(run):
    url = run.get("html_url")
    attempt = run.get("run_attempt")
    if url and attempt and "/attempts/" not in url:
        return f"{url.rstrip('/')}/attempts/{attempt}"
    return url


def run_window(runs):
    if not all(run.get("status") == "completed" and run.get("run_started_at") and run.get("updated_at") for run in runs):
        return None
    try:
        starts = [datetime.fromisoformat(run["run_started_at"]) for run in runs]
        finishes = [datetime.fromisoformat(run["updated_at"]) for run in runs]
        if any(start.tzinfo is None or finish.tzinfo is None or finish < start
               for start, finish in zip(starts, finishes, strict=True)):
            return None
        return int((max(finishes) - min(starts)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return None


def required_gate(observed, key, required, target_outcome):
    if key in observed:
        return observed[key]
    if key in required:
        fallback = target_outcome if target_outcome in ("PENDING", "NOT_RUN") else "UNKNOWN"
        return {"status": fallback}
    return None


def target_observations(batch, result, run):
    observed = {row["request_id"]: row for row in result.get("targets", [])}
    finished = run.get("status") == "completed"
    conclusion = run.get("conclusion")
    all_passed = all(observed.get(target["request_id"], {}).get("outcome") == "PASSED" for target in batch["targets"])
    cleanup_failed = result.get("cleanup", {}).get("status") == "FAILED"
    # A failing run can still confirm individual target results or a cleanup failure.
    # An all-pass artifact cannot establish approval when the run contradicts it.
    contradicts_passes = not finished or (
        all_passed and conclusion != "success" and not (conclusion == "failure" and cleanup_failed)
    )
    if contradicts_passes:
        return {
            key: {**row, "outcome": "INCONCLUSIVE",
                  "gates": {gate: value for gate, value in row.get("gates", {}).items()
                            if value["status"] != "PASSED"}}
            if row["outcome"] == "PASSED" else row
            for key, row in observed.items()
        }
    return observed


def display_target(planned, observed, default, *, partial):
    target = planned["target"]
    outcome = observed["outcome"] if observed else default
    gates = observed.get("gates", {}) if observed else {}
    required = planned["required_gates"]
    statuses = [required_gate(gates, key, required, outcome) for key in required]
    if outcome == "PASSED":
        if any(status["status"] == "FAILED" for status in statuses):
            outcome = "FAILED"
        elif any(status["status"] != "PASSED" for status in statuses):
            outcome = "INCONCLUSIVE"
    if outcome == "PENDING" and partial:
        outcome = "INCONCLUSIVE"

    product = target["orchestrator"]
    scenario = {"managed": "Managed Node Groups", "karpenter": "Karpenter", "ec2": "EC2"}.get(
        target["scenario"], target["scenario"])
    row = {"product": product, "scenario": scenario, "architecture": target["architecture"],
           "region": target["region"], "outcome": outcome}
    if target.get("kubernetes_version"):
        row["kubernetes"] = target["kubernetes_version"]
    if target.get("variant"):
        row["variant"] = target["variant"]
    if observed and observed.get("detail", "").strip():
        row["detail"] = observed["detail"]
    return row, gates


def consolidate(campaign, records, *, partial=False, execution_url=None, evidence_url=None):
    """Combine an immutable campaign and records keyed by batch ID from the collector."""
    rows = []
    gates = {key: [] for key in GATES}
    optional_gates = {key: [] for key in GATES}
    cleanups = []
    runs = []
    revision = []
    def append(planned, observed, default, finished=False):
        row, observations = display_target(planned, observed, default, partial=partial or finished)
        rows.append(row)
        for key in GATES:
            gate = required_gate(observations, key, planned["required_gates"], row["outcome"])
            if key in planned["required_gates"]:
                gates[key].append(gate)
            elif gate:
                optional_gates[key].append(gate)

    for batch in campaign["batches"]:
        record = records.get(batch["batch_id"], {})
        result = record.get("result") or {}
        run = record.get("run") or {}
        covered = target_observations(batch, result, run)
        finished = run.get("status") == "completed"
        default = "INCONCLUSIVE" if partial or finished else "PENDING"
        if record.get("status") in ("NOT_RUN", "PLANNED", "DISPATCH_REJECTED") and partial:
            default = "NOT_RUN"
        for planned in batch["targets"]:
            append(planned, covered.get(planned["request_id"]), default, finished)
        cleanups.append(result.get("cleanup"))
        runs.append(run)
        revision.append({"batch_id": batch["batch_id"], "result": result or None,
                         "status": record.get("status"), "run_id": run.get("id"), "run_attempt": run.get("run_attempt"),
                         "conclusion": run.get("conclusion")})

    waiting = campaign.get("waiting_targets", {})
    for slot in waiting.values():
        outcome = "NOT_RUN" if partial else "PENDING"
        detail = ("Aguardando solicitação na campanha." if slot["target"]["ami_id"]
                  else "Aguardando confirmação da AMI e solicitação.")
        append(slot, {"outcome": outcome, "detail": detail}, outcome)

    if not rows:
        raise ValueError("A campanha precisa ter ao menos um alvo previsto.")
    if not waiting and runs and all(run.get("conclusion") == "cancelled" for run in runs):
        state = "CANCELLED"
    elif partial:
        state = "INCONCLUSIVE"
    elif any(row["outcome"] == "PENDING" for row in rows):
        state = "IN_PROGRESS"
    else:
        state = "COMPLETED"

    gate_summary = {}
    for key, observations in gates.items():
        if observations:
            gate_summary[key] = observe(observations)
        else:
            observation = observe(optional_gates[key]) or {"status": "NOT_APPLICABLE"}
            gate_summary[key] = {**observation, "required": False}

    release = campaign["release"]
    certification_type = {
        "incremental": "Certificação incremental",
        "backlog": "Certificação de alvos selecionados",
        "regression": "Regressão integral",
    }.get(campaign.get("source"), "Certificação de Bottlerocket")
    if campaign.get("scope") == "selected":
        certification_type = "Certificação · escopo de alvos selecionados"
    consolidated = {
        "schema_version": "1", "certification_id": campaign["campaign_id"], "simulated": False,
        "version": release.get("tag") or release["version"],
        "certification_type": certification_type,
        "state": state, "targets": rows, "evidence_digest": digest(revision),
        "quality_gates": gate_summary,
        "cleanup": consolidate_cleanup(cleanups, evidence_url=evidence_url),
    }
    if campaign.get("environment"):
        consolidated["environment"] = campaign["environment"]
    elapsed = run_window(runs) if not waiting else None
    if elapsed is not None:
        consolidated["duration_seconds"] = elapsed
    links = {}
    remote = list(dict.fromkeys(url for run in runs if (url := run_link(run))))
    if execution_url or remote:
        links["execution"] = execution_url or remote[0]
    if release.get("url"):
        links["release_notes"] = release["url"]
    evidence = [{"title": "Consolidado da campanha", "url": evidence_url}] if evidence_url else []
    evidence.extend({"title": f"Execução remota {index}", "url": url}
                    for index, url in enumerate(remote, 1) if url != links.get("execution"))
    if evidence:
        links["evidence"] = evidence[:5]
    consolidated["links"] = links
    validate_campaign(consolidated)
    return consolidated
