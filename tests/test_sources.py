import io
import json
import unittest
from datetime import UTC, datetime
from email.message import Message
from http.client import IncompleteRead
from unittest.mock import Mock, call
from urllib.error import HTTPError

from watcher.sources import (
    RELEASES_API,
    VARIANTS_API,
    DiscoveryError,
    ami_availability,
    discover_releases,
    discover_variants,
    eks_support,
    normalize_releases,
)

NOW = "2026-08-01T12:00:00Z"
REGION = "sa-east-1"
URL = "https://github.com/bottlerocket-os/bottlerocket/releases/tag/"
PAGE_2 = "https://api.github.com/repositories/179385712/releases?per_page=100&page=2"


def release(tag, number, **flags):
    return {
        "tag_name": tag, "id": number, "published_at": NOW, "html_url": URL + tag,
        "draft": False, "prerelease": False, **flags,
    }


def page(data, link=None):
    response = io.BytesIO(json.dumps(data).encode())
    response.headers = {"Link": link}
    return response


def http_error(status, headers=None, body=b""):
    message = Message()
    for header, value in (headers or {}).items():
        message[header] = value
    return HTTPError(RELEASES_API, status, "fixture", message, io.BytesIO(body))


class GithubTests(unittest.TestCase):
    def test_h62_pagination_filters_sort_and_preserve_original_tag(self):
        opener = Mock(side_effect=[
            page(
                [
                    release("v1.9.20", 1), release("v2.0.0", 2, draft=True),
                    release("v1.10.2-rc.1", 3), release("v3.0.0", 4, prerelease=True),
                ],
                f'<{PAGE_2}>; rel="next", <{PAGE_2}>; rel="last"',
            ),
            page([release("stable", 5), release("v1.10.0", 6), release("1.10.1", 7), release("v01.1.0", 8)]),
        ])
        observed = discover_releases("ephemeral-fixture", opener=opener)
        self.assertEqual([row["version"] for row in observed], ["1.10.1", "1.10.0", "1.9.20"])
        self.assertEqual([row["tag"] for row in observed], ["1.10.1", "v1.10.0", "v1.9.20"])
        self.assertEqual(observed[0]["release_id"], 7)
        self.assertEqual(observed[0]["url"], URL + "1.10.1")
        self.assertEqual(observed[0]["published_at"], NOW)
        first, second = [args[0][0] for args in opener.call_args_list]
        self.assertEqual(first.full_url, RELEASES_API + "?per_page=100")
        self.assertEqual(second.full_url, PAGE_2)
        self.assertEqual(second.headers["Authorization"], "Bearer ephemeral-fixture")
        self.assertTrue(all(args.kwargs["timeout"] == 10 for args in opener.call_args_list))

    def test_h62_variants_use_the_release_tag_not_target_commitish(self):
        versions = normalize_releases([release("v1.10.0", 1, target_commitish="develop")])
        commit = "a" * 40
        opener = Mock(side_effect=[page({"sha": commit}), page([
            {"name": "README.md", "type": "file", "path": "variants/README.md"},
            {"name": "aws-ecs-2", "type": "dir", "path": "variants/aws-ecs-2"},
            {"name": "aws-k8s-1.33", "type": "dir", "path": "variants/aws-k8s-1.33"},
        ])])
        resolved = discover_variants(versions, opener=opener)
        expected = VARIANTS_API + "?ref=" + commit
        first, second = [args[0][0] for args in opener.call_args_list]
        self.assertEqual(first.full_url, "https://api.github.com/repos/bottlerocket-os/bottlerocket/commits/refs%2Ftags%2Fv1.10.0")
        self.assertEqual(second.full_url, expected)
        self.assertEqual(resolved["1.10.0"]["source"], expected)
        self.assertEqual(resolved["1.10.0"]["commit"], commit)
        self.assertEqual(resolved["1.10.0"]["variants"], ["aws-ecs-2", "aws-k8s-1.33"])

    def test_h62_pagination_stays_inside_official_repository(self):
        opener = Mock(return_value=page([release("v1.10.0", 1)], '<https://example.invalid/api>; rel="next"'))
        with self.assertRaises(DiscoveryError) as error:
            discover_releases("ephemeral-fixture", opener=opener)
        self.assertEqual(error.exception.kind, "INVALID_PAGINATION")
        self.assertEqual(opener.call_count, 1)

    def test_h70_incomplete_pagination_never_returns_partial_collection(self):
        opener = Mock(side_effect=[
            page([release("v1.10.0", 1)], f'<{PAGE_2}>; rel="next"'),
            TimeoutError(), TimeoutError(), TimeoutError(),
        ])
        sleep = Mock()
        with self.assertRaises(DiscoveryError) as error:
            discover_releases(opener=opener, sleep=sleep)
        self.assertEqual(error.exception.kind, "TIMEOUT")
        self.assertEqual(sleep.call_args_list, [call(1), call(2)])
        self.assertEqual(opener.call_count, 4)

    def test_h70_rate_limit_respects_retry_after_and_bounds_attempts(self):
        opener = Mock(side_effect=[
            http_error(429, {"Retry-After": "5"}),
            http_error(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1015"}),
            http_error(403, {"Retry-After": "10"}),
        ])
        sleep = Mock()
        with self.assertRaises(DiscoveryError) as error:
            discover_releases(opener=opener, sleep=sleep, clock=lambda: 1000)
        self.assertEqual(error.exception.kind, "RATE_LIMIT")
        self.assertEqual(sleep.call_args_list, [call(5), call(15)])
        self.assertEqual(opener.call_count, 3)

    def test_h70_rate_limit_outside_budget_exits_without_early_retry(self):
        opener = Mock(side_effect=http_error(429, {"Retry-After": "3600"}))
        sleep = Mock()
        with self.assertRaises(DiscoveryError) as error:
            discover_releases(opener=opener, sleep=sleep)
        self.assertEqual(error.exception.kind, "RATE_LIMIT")
        sleep.assert_not_called()

    def test_h70_transient_response_can_recover(self):
        opener = Mock(side_effect=[http_error(503), page([release("v1.10.0", 1)])])
        sleep = Mock()
        self.assertEqual(discover_releases(opener=opener, sleep=sleep)[0]["version"], "1.10.0")
        sleep.assert_called_once_with(1)

    def test_h70_truncated_page_can_be_retried(self):
        broken = Mock()
        broken.__enter__ = Mock(return_value=broken)
        broken.__exit__ = Mock(return_value=False)
        broken.read.side_effect = IncompleteRead(b"[", 1)
        opener = Mock(side_effect=[broken, page([release("v1.10.0", 1)])])
        pause = Mock()
        self.assertEqual(discover_releases(opener=opener, sleep=pause)[0]["version"], "1.10.0")
        pause.assert_called_once_with(1)

    def test_h70_invalid_empty_credentials_and_denial_are_distinct(self):
        cases = [
            (Mock(return_value=page([])), "EMPTY_COLLECTION"),
            (Mock(return_value=page({"message": "Unexpected"})), "INVALID_RESPONSE"),
            (Mock(side_effect=http_error(401)), "CREDENTIALS"),
            (Mock(side_effect=http_error(403)), "ACCESS_DENIED"),
        ]
        for opener, category in cases:
            with self.subTest(category=category), self.assertRaises(DiscoveryError) as error:
                discover_releases(opener=opener)
            self.assertEqual(error.exception.kind, category)
            self.assertEqual(opener.call_count, 1)

    def test_h70_repeated_rows_do_not_replace_a_complete_catalog(self):
        records = [release("v1.10.0", 1)]
        opener = Mock(side_effect=[page(records, f'<{PAGE_2}>; rel="next"'), page(records)])
        with self.assertRaises(DiscoveryError) as error:
            discover_releases(opener=opener)
        self.assertEqual(error.exception.kind, "INVALID_RESPONSE")


class SdkFailure(Exception):
    def __init__(self, code):
        self.response = {"Error": {"Code": code}}


class AwsAdapterTests(unittest.TestCase):
    def test_h66_eks_adapter_paginates_with_standard_support_and_records_dates(self):
        sdk = Mock()
        sdk.meta.region_name = REGION
        sdk.describe_cluster_versions.side_effect = [
            {
                "clusterVersions": [{
                    "clusterVersion": "1.33", "versionStatus": "STANDARD_SUPPORT",
                    "endOfStandardSupportDate": datetime(2027, 2, 1, tzinfo=UTC),
                }],
                "nextToken": "page-2",
            },
            {"clusterVersions": [{"clusterVersion": "1.34", "versionStatus": "STANDARD_SUPPORT"}]},
        ]
        result = eks_support(sdk, region=REGION, observed_at=NOW)
        self.assertEqual(result["status"], "CONFIRMED")
        self.assertEqual(result["region"], REGION)
        self.assertEqual(result["valid_until"], "2026-08-01T18:00:00Z")
        self.assertEqual(result["versions"]["1.33"]["end_of_standard_support"], "2027-02-01T00:00:00Z")
        self.assertEqual(set(result["versions"]), {"1.33", "1.34"})
        self.assertEqual(sdk.describe_cluster_versions.call_args_list, [
            call(versionStatus="STANDARD_SUPPORT", maxResults=100),
            call(versionStatus="STANDARD_SUPPORT", maxResults=100, nextToken="page-2"),
        ])

    def test_h69_exact_ssm_parameter_and_parameter_revision_are_separate(self):
        sdk = Mock()
        sdk.meta.region_name = REGION
        path = "/aws/service/bottlerocket/aws-ecs-2/arm64/1.10.0/image_id"
        sdk.get_parameter.return_value = {
            "Parameter": {"Name": path, "Value": "ami-0123456789abcdef0", "Version": 8},
        }
        result = ami_availability(
            sdk, variant="aws-ecs-2", architecture="arm64", version="1.10.0", region=REGION, observed_at=NOW,
        )
        sdk.get_parameter.assert_called_once_with(Name=path, WithDecryption=False)
        self.assertEqual(result["status"], "CONFIRMED")
        self.assertEqual(result["parameter_version"], 8)
        self.assertEqual(result["ami_id"], "ami-0123456789abcdef0")
        self.assertEqual(result["observed_at"], NOW)
        self.assertEqual(result["region"], REGION)
        with self.assertRaises(ValueError):
            ami_availability(
                sdk, variant="aws-ecs-2", architecture="arm64", version="latest", region=REGION, observed_at=NOW,
            )

    def test_h70_aws_credentials_denial_absence_and_transient_errors(self):
        args = dict(variant="aws-ecs-2", architecture="x86_64", version="1.10.0", region=REGION, observed_at=NOW)
        self.assertEqual(ami_availability(None, **args)["status"], "NOT_EXECUTED")
        self.assertEqual(eks_support(None, region=REGION, observed_at=NOW)["status"], "NOT_EXECUTED")
        sdk = Mock()
        sdk.meta.region_name = REGION
        for error, status, reason in [
            (SdkFailure("NoCredentialsError"), "NOT_EXECUTED", "CREDENTIALS_UNAVAILABLE"),
            (SdkFailure("AccessDeniedException"), "NOT_EXECUTED", "ACCESS_DENIED"),
            (SdkFailure("ParameterNotFound"), "PENDING", "PARAMETER_ABSENT"),
            (TimeoutError(), "QUERY_ERROR", "TIMEOUT"),
            (SdkFailure("ThrottlingException"), "QUERY_ERROR", "THROTTLED"),
            (SdkFailure("InternalServerError"), "QUERY_ERROR", "SERVICE_ERROR"),
        ]:
            with self.subTest(reason=reason):
                sdk.get_parameter.side_effect = error
                result = ami_availability(sdk, **args)
                self.assertEqual((result["status"], result["reason"], result["ami_id"]), (status, reason, None))
