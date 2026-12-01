"""Collect regional AWS observations using the AWS CLI and its credential chain."""

import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
from types import SimpleNamespace

from .matrix import plan_matrix
from .sources import DiscoveryError, _aws_failure, ami_availability, eks_support

REGION = "sa-east-1"


class AwsCliError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class AwsCli:
    def __init__(self, region):
        self.meta = SimpleNamespace(region_name=region)

    def call(self, operation, *arguments, no_paginate=False):
        pagination = ["--no-paginate"] if no_paginate else []
        try:
            result = subprocess.run(
                ["aws", *operation.split(), *arguments, *pagination, "--region", self.meta.region_name,
                 "--output", "json", "--no-cli-pager", "--no-cli-auto-prompt",
                 "--cli-connect-timeout", "5", "--cli-read-timeout", "15"],
                capture_output=True, text=True, timeout=45,
            )
        except FileNotFoundError as error:
            raise AwsCliError("NoCredentialsError") from error
        except subprocess.TimeoutExpired as error:
            raise TimeoutError("AWS CLI request timed out") from error
        if result.returncode:
            match = re.search(r"\(([A-Za-z0-9.]+)\) when calling", result.stderr)
            if match:
                raise AwsCliError(match[1])
            if "Unable to locate credentials" in result.stderr:
                raise AwsCliError("NoCredentialsError")
            raise AwsCliError("CliError")
        return json.loads(result.stdout)

    def describe_cluster_versions(self, **arguments):
        return self.call(
            "eks describe-cluster-versions", "--cli-input-json", json.dumps(arguments), no_paginate=True,
        )

    def get_parameter(self, *, Name, WithDecryption):
        if WithDecryption:
            raise ValueError("Bottlerocket parameters are public strings")
        return self.call("ssm get-parameter", "--name", Name, "--no-with-decryption")

    def describe_image(self, image_id):
        return self.call(
            "ec2 describe-images", "--image-ids", image_id, "--owners", "amazon",
            "--filters", "Name=is-public,Values=true",
            "--include-deprecated", "--include-disabled", no_paginate=True,
        )["Images"]


def verify_role(client, expected_arn, session):
    try:
        identity = client.call("sts get-caller-identity")
        match = re.fullmatch(r"arn:aws:iam::([0-9]{12}):role/([A-Za-z0-9+=,.@_/-]+)", expected_arn)
        if match and identity["Arn"] == f"arn:aws:sts::{match[1]}:assumed-role/{match[2].rsplit('/', 1)[-1]}/{session}":
            if identity["Account"] == match[1]:
                return
    except (AwsCliError, KeyError, TypeError, ValueError, TimeoutError) as error:
        raise DiscoveryError("STS_IDENTITY_UNVERIFIED", "STS could not verify the expected role session") from error
    raise DiscoveryError("STS_IDENTITY_MISMATCH", "STS did not return the expected dedicated role session")


def _image_observation(client, target, observed_at, *, verify_ec2=True):
    observation = ami_availability(
        client, variant=target["variant"], architecture=target["architecture"],
        version=target["bottlerocket_version"], region=target["region"], observed_at=observed_at,
    )
    if observation["status"] != "CONFIRMED":
        return observation
    ami_id = observation["ami_id"]
    if not verify_ec2:
        return {**observation, "discovered_ami_id": ami_id, "ami_id": None,
                "status": "PENDING", "reason": "EC2_VERIFICATION_NOT_EXECUTED"}
    observation.update(
        source="AWS SSM GetParameter + EC2 DescribeImages", discovered_ami_id=ami_id, ami_id=None,
    )
    try:
        images = client.describe_image(ami_id)
    except (AwsCliError, TimeoutError) as error:
        if str(error) == "InvalidAMIID.NotFound":
            return {**observation, "status": "PENDING", "reason": "EC2_IMAGE_NOT_FOUND"}
        status, reason = _aws_failure(error)
        return {**observation, "status": status, "reason": f"EC2_{reason}"}
    except (KeyError, ValueError):
        return {**observation, "status": "QUERY_ERROR", "reason": "EC2_INVALID_RESPONSE"}
    if images == []:
        return {**observation, "status": "PENDING", "reason": "EC2_IMAGE_NOT_FOUND"}
    if not isinstance(images, list) or len(images) != 1 or not isinstance(images[0], dict):
        return {**observation, "status": "QUERY_ERROR", "reason": "EC2_INVALID_RESPONSE"}
    image = images[0]
    if (
        image.get("ImageId") != ami_id or image.get("Architecture") != target["architecture"]
        or image.get("ImageOwnerAlias") != "amazon" or image.get("Public") is not True
    ):
        return {**observation, "status": "PENDING", "reason": "EC2_IMAGE_IDENTITY_MISMATCH"}
    observation["ec2"] = {
        "architecture": image["Architecture"],
        "state": image.get("State"),
        "publisher": image["ImageOwnerAlias"],
        "public": image["Public"],
        "deprecation_time": image.get("DeprecationTime"),
    }
    try:
        deprecation = image.get("DeprecationTime")
        deprecated = bool(deprecation and datetime.fromisoformat(deprecation) <= datetime.fromisoformat(observed_at))
    except (TypeError, ValueError):
        return {**observation, "status": "QUERY_ERROR", "reason": "EC2_INVALID_RESPONSE"}
    if image.get("State") != "available" or deprecated:
        return {**observation, "status": "PENDING", "reason": "EC2_IMAGE_DEPRECATED" if deprecated else "EC2_IMAGE_UNAVAILABLE"}
    return {**observation, "ami_id": ami_id, "reason": "SSM_AND_EC2_CONFIRMED"}


def collect_observations(releases, policy, evidence, observed_at, *, verify_ec2=True,
                         client_factory=AwsCli, allowed_regions=(REGION,)):
    if not set(policy["regions"]) <= set(allowed_regions):
        raise ValueError("AWS reads must stay within the installation's authorized metadata regions")
    clients = {region: client_factory(region) for region in policy["regions"]}
    support = {}
    for region, client in clients.items():
        observed = eks_support(client, region=region, observed_at=observed_at)
        if observed["status"] != "CONFIRMED" or not observed["versions"]:
            raise DiscoveryError(
                "AWS_EKS_INCOMPLETE",
                f"EKS support collection failed for {region} ({observed.get('reason') or 'EMPTY_STANDARD_SUPPORT'})",
            )
        support[region] = observed
    evidence = {**evidence, "eks_support": support}
    rows = plan_matrix(releases[:policy["window_size"]], policy, evidence, as_of=observed_at)
    targets = {region: {} for region in clients}
    for row in rows:
        parameter = row["availability"]["parameter"]
        if row["eligibility"]["status"] == "CONFIRMED" and parameter:
            target = row["target"]
            targets[target["region"]][parameter] = target
    amis = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for region, client in clients.items():
            observe = partial(_image_observation, client, observed_at=observed_at, verify_ec2=verify_ec2)
            observations = dict(zip(targets[region], pool.map(observe, targets[region].values())))
            failures = sorted({
                row["reason"] for row in observations.values() if row["status"] in {"NOT_EXECUTED", "QUERY_ERROR"}
            })
            if failures:
                raise DiscoveryError("AWS_AMI_INCOMPLETE", f"AMI collection failed for {region} ({', '.join(failures)})")
            amis[region] = observations
    return {**evidence, "amis": amis,
            "image_verification": "SSM_AND_EC2" if verify_ec2 else "SSM_ONLY"}
