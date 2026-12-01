"""Normalized, synthetic campaign results for the personal notification POC."""

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "teams"
OUTCOMES = ("PASSED", "FAILED", "PENDING", "NOT_RUN")
PRODUCTS = {
    "eks-mng": "EKS Managed Node Group",
    "eks-karpenter": "EKS Karpenter",
    "ecs-ec2": "ECS sobre EC2",
}

# These five campaigns are the agreed examples. Check the declared scenario
# against observed targets before letting its headline reach the renderer.
SCENARIOS = {
    "success": ((18, 0, 0, 0), "DESTROYED"),
    "certification_failed": ((16, 2, 0, 0), "DESTROYED"),
    "partial": ((12, 0, 6, 0), "UNKNOWN"),
    "cleanup_failed": ((18, 0, 0, 0), "FAILED"),
    "cancelled": ((4, 0, 0, 14), "UNKNOWN"),
}


def validate_fixture(fixture):
    required = {"simulated", "scenario", "version", "duration_minutes", "cleanup", "planned", "counts", "targets"}
    if not isinstance(fixture, dict) or set(fixture) != required or fixture["simulated"] is not True:
        raise ValueError("Esperada uma campanha simulada com todos os campos da POC.")
    if fixture["scenario"] not in SCENARIOS or fixture["version"] != "v1.70.0":
        raise ValueError("Cenário ou versão fora da campanha ilustrativa.")
    if type(fixture["duration_minutes"]) is not int or fixture["duration_minutes"] <= 0:
        raise ValueError("A duração simulada precisa ser um número positivo de minutos.")
    counts = fixture["counts"]
    if not isinstance(counts, dict) or set(counts) != set(OUTCOMES):
        raise ValueError("Categorias de cobertura inválidas.")
    if any(type(n) is not int or n < 0 for n in counts.values()):
        raise ValueError("As contagens precisam ser inteiros não negativos.")

    targets = fixture["targets"]
    if not isinstance(targets, list) or type(fixture["planned"]) is not int or len(targets) != fixture["planned"]:
        raise ValueError("Cada combinação prevista precisa ter uma entrada na campanha.")
    identities = set()
    observed = Counter()
    products = set()
    for target in targets:
        fields = {"product", "kubernetes", "architecture", "region", "outcome"}
        if not isinstance(target, dict) or not fields <= target.keys() <= fields | {"detail"}:
            raise ValueError("Campos de alvo incompletos ou inesperados.")
        product, version = target["product"], target["kubernetes"]
        if product not in PRODUCTS or target["architecture"] not in ("arm64", "x86_64"):
            raise ValueError("Produto ou arquitetura inválida.")
        if not isinstance(target["region"], str) or not re.fullmatch(r"[a-z]{2}-[a-z]+-[1-9]\d*", target["region"]):
            raise ValueError("Região inválida.")
        if product == "ecs-ec2":
            if version is not None:
                raise ValueError("O cenário ECS sobre EC2 não usa Kubernetes.")
        elif not isinstance(version, str) or not re.fullmatch(r"1\.\d+", version):
            raise ValueError("Versão de Kubernetes ausente ou inválida no alvo EKS.")
        identity = (product, version, target["architecture"], target["region"])
        if identity in identities or target["outcome"] not in OUTCOMES:
            raise ValueError("Combinação duplicada ou resultado de alvo inválido.")
        if target["outcome"] == "FAILED":
            detail = target.get("detail")
            if not isinstance(detail, str) or not detail.strip() or len(detail) > 180:
                raise ValueError("Cada reprovação requer uma descrição curta.")
        elif "detail" in target:
            raise ValueError("A descrição de falha pertence apenas a um alvo reprovado.")
        products.add(product)
        identities.add(identity)
        observed[target["outcome"]] += 1

    if products != set(PRODUCTS) or any(counts[k] != observed[k] for k in OUTCOMES):
        raise ValueError("Cobertura declarada diverge dos resultados por alvo.")
    expected, cleanup = SCENARIOS[fixture["scenario"]]
    if tuple(counts[k] for k in OUTCOMES) != expected or fixture["cleanup"] != cleanup:
        raise ValueError("Os resultados ou a limpeza contradizem o cenário escolhido.")


def load_fixture(scenario):
    if scenario not in SCENARIOS:
        raise ValueError("Cenário desconhecido.")
    fixture = json.loads((FIXTURES / f"{scenario}.json").read_text(encoding="utf-8"))
    validate_fixture(fixture)
    if fixture["scenario"] != scenario:
        raise ValueError("A identidade da fixture diverge do cenário solicitado.")
    return fixture


def event_id(fixture):
    normalized = json.dumps(fixture, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "poc05a-" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]
