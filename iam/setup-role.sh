#!/usr/bin/env bash
set -euo pipefail

fail() {
  echo "$*" >&2
  exit 1
}

if [[ $# -lt 3 || $# -gt 4 ]]; then
  fail 'Usage: bash iam/setup-role.sh {apply|verify|simulate} AWS_ACCOUNT_ID CONFIRMED_SUBJECT [--allow-regional-image-metadata]'
fi

operation="$1"
account="$2"
subject="$3"
image_metadata="${4:-}"
role_name=${WATCHER_ROLE_NAME:-containers-products-bottlerocket-watcher}
policy_name=BottlerocketWatcherReadOnly
region=sa-east-1
issuer=${WATCHER_OIDC_ISSUER:-token.actions.githubusercontent.com}
audience=sts.amazonaws.com
role_arn="arn:aws:iam::$account:role/$role_name"
provider_arn="arn:aws:iam::$account:oidc-provider/$issuer"
policy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

case "$operation" in apply|verify|simulate) ;; *) fail 'Unrecognized operation' ;; esac
[[ "$account" =~ ^[0-9]{12}$ ]] || fail 'Expected the approved 12-digit AWS account ID'
[[ "$subject" =~ ^repo:[A-Za-z0-9_.-]+(@[0-9]+)?/[A-Za-z0-9_.-]+(@[0-9]+)?:ref:refs/heads/[A-Za-z0-9_./-]+$ ]] ||
  fail 'Provide the exact OIDC subject observed on the control branch'
[[ "$role_name" =~ ^[A-Za-z0-9+=,.@_-]{1,64}$ ]] || fail 'Invalid role name'
[[ "$issuer" =~ ^[A-Za-z0-9.-]+(/[A-Za-z0-9._/-]+)?$ ]] || fail 'Invalid issuer host or path'
[[ -z "$image_metadata" || "$image_metadata" == --allow-regional-image-metadata ]] || fail 'Unrecognized option'

aws_json() {
  aws --no-cli-pager --no-cli-auto-prompt --output json --region "$region" "$@"
}

actual_account="$(aws_json sts get-caller-identity | jq -er '.Account')"
[[ "$actual_account" == "$account" ]] || fail 'The local AWS session does not match the authorized account'
aws_json iam get-open-id-connect-provider --open-id-connect-provider-arn "$provider_arn" |
  jq -e --arg issuer "$issuer" --arg audience "$audience" '
    (.Url == $issuer or .Url == ("https://" + $issuer)) and (.ClientIDList | index($audience) != null)
  ' >/dev/null || fail 'The existing OIDC provider is absent or incompatible'

tmp="$(mktemp -d)"
cleanup() {
  local name
  for name in trust.json permissions.json role.json error inline.json; do
    if [[ -f "$tmp/$name" ]]; then
      rm "$tmp/$name"
    fi
  done
  rmdir "$tmp"
}
trap cleanup EXIT
jq -n --arg issuer "$issuer" --arg principal "$provider_arn" --arg audience "$audience" --arg subject "$subject" '
  {
    Version:"2012-10-17",
    Statement:[{
      Effect:"Allow",
      Principal:{Federated:$principal},
      Action:"sts:AssumeRoleWithWebIdentity",
      Condition:{StringEquals:{
        ($issuer + ":aud"): $audience,
        ($issuer + ":sub"): $subject
      }}
    }]
  }
' > "$tmp/trust.json"
if [[ -n "$image_metadata" ]]; then
  jq --slurpfile ec2 "$policy_dir/permissions-ec2.json"     '.Statement += $ec2' "$policy_dir/permissions.json" > "$tmp/permissions.json"
else
  cp "$policy_dir/permissions.json" "$tmp/permissions.json"
fi

aws_writes=0
if ! aws_json iam get-role --role-name "$role_name" > "$tmp/role.json" 2> "$tmp/error"; then
  [[ "$operation" == apply ]] || fail 'Unable to read the dedicated role'
  [[ "$(< "$tmp/error")" == *'(NoSuchEntity) when calling the GetRole operation'* ]] ||
    fail 'IAM did not confirm that the dedicated role is absent'
  aws_json iam create-role --role-name "$role_name" --max-session-duration 3600     --assume-role-policy-document "file://$tmp/trust.json" >/dev/null
  aws_writes=$((aws_writes + 1))
  aws_json iam wait role-exists --role-name "$role_name"
  aws_json iam get-role --role-name "$role_name" > "$tmp/role.json"
fi
jq -e --arg arn "$role_arn" --slurpfile trust "$tmp/trust.json" '
  .Role.Arn == $arn and .Role.Path == "/" and .Role.MaxSessionDuration == 3600
  and (.Role.PermissionsBoundary == null) and (.Role.AssumeRolePolicyDocument == $trust[0])
' "$tmp/role.json" >/dev/null || fail 'The existing role differs from the approved trust, path, duration or boundary'

aws_json iam list-attached-role-policies --role-name "$role_name" |
  jq -e '.AttachedPolicies == []' >/dev/null || fail 'Unexpected managed policies on the dedicated role'
policies="$(aws_json iam list-role-policies --role-name "$role_name" | jq -ec '.PolicyNames')"
expected_policies="$(jq -nc --arg policy "$policy_name" '[$policy]')"
write_policy=false
case "$policies" in
  "$expected_policies")
    aws_json iam get-role-policy --role-name "$role_name" --policy-name "$policy_name" > "$tmp/inline.json"
    if ! jq -e --slurpfile expected "$tmp/permissions.json"       '.PolicyDocument == $expected[0]' "$tmp/inline.json" >/dev/null; then
      if [[ "$operation" == apply && -n "$image_metadata" ]] &&
          jq -e --slurpfile restricted "$policy_dir/permissions.json"             '.PolicyDocument == $restricted[0]' "$tmp/inline.json" >/dev/null; then
        write_policy=true
      else
        fail 'Existing inline policy differs from the intended permissions'
      fi
    fi
    ;;
  '[]')
    [[ "$operation" == apply ]] || fail 'Dedicated inline policy is absent'
    write_policy=true
    ;;
  *) fail 'Unexpected inline policies on the dedicated role' ;;
esac

if [[ "$write_policy" == true ]]; then
  aws_json iam put-role-policy --role-name "$role_name" --policy-name "$policy_name"     --policy-document "file://$tmp/permissions.json"
  aws_writes=$((aws_writes + 1))
  aws_json iam get-role-policy --role-name "$role_name" --policy-name "$policy_name" |
    jq -e --slurpfile expected "$tmp/permissions.json" '.PolicyDocument == $expected[0]' >/dev/null ||
    fail 'Inline policy readback did not match the intended permissions'
fi

simulate_case() {
  local label="$1" expected="$2" target_region="$3" resource="$4"
  shift 4
  aws_json iam simulate-principal-policy     --policy-source-arn "$role_arn"     --action-names "$@" --resource-arns "$resource"     --context-entries "ContextKeyName=aws:RequestedRegion,ContextKeyValues=$target_region,ContextKeyType=string" |
    jq -e --arg label "$label" --arg expected "$expected" --arg region "$target_region" --argjson count "$#" '
      .EvaluationResults | if length != $count or any(.EvalDecision != $expected) then
        error("Unexpected policy decision for " + $label)
      else
        {case:$label, region:$region, checks: map({action:.EvalActionName, decision:.EvalDecision})}
      end
    '
}

if [[ "$operation" == simulate ]]; then
  public_parameter=arn:aws:ssm:sa-east-1::parameter/aws/service/bottlerocket/aws-ecs-2/arm64/1.70.0/image_id
  simulate_case public_bottlerocket_parameter allowed "$region" "$public_parameter" ssm:GetParameter
  simulate_case regional_eks_version_catalog allowed "$region" '*' eks:DescribeClusterVersions
  image_decision=implicitDeny
  [[ -z "$image_metadata" ]] || image_decision=allowed
  simulate_case regional_ec2_image_metadata "$image_decision" "$region" '*' ec2:DescribeImages
  simulate_case private_parameter implicitDeny "$region"     "arn:aws:ssm:sa-east-1:$account:parameter/aws/service/bottlerocket/aws-ecs-2/arm64/1.70.0/image_id"     ssm:GetParameter
  simulate_case unrelated_public_namespace implicitDeny "$region"     'arn:aws:ssm:sa-east-1::parameter/aws/service/other-project/arm64/1.70.0/image_id' ssm:GetParameter
  simulate_case non_image_public_parameter implicitDeny "$region"     'arn:aws:ssm:sa-east-1::parameter/aws/service/bottlerocket/aws-ecs-2/arm64/1.70.0/image_name' ssm:GetParameter
  simulate_case other_region_describe implicitDeny us-east-1 '*' eks:DescribeClusterVersions ec2:DescribeImages
  simulate_case other_region_parameter implicitDeny us-east-1     'arn:aws:ssm:us-east-1::parameter/aws/service/bottlerocket/aws-ecs-2/arm64/1.70.0/image_id' ssm:GetParameter
  simulate_case unused_parameter_permissions implicitDeny "$region" "$public_parameter"     ssm:GetParameters ssm:GetParametersByPath ssm:PutParameter
  simulate_case prohibited_account_operations implicitDeny "$region" '*'     ec2:RunInstances ec2:DescribeInstances eks:CreateCluster eks:DescribeCluster iam:CreateRole iam:PassRole organizations:ListAccounts
fi

jq -n --arg operation "$operation" --arg role "$role_name" --arg policy "$policy_name"   --arg subject "$subject" --arg issuer "$issuer" --arg audience "$audience"   --arg region "$region" --arg imageMetadata "$image_metadata" --argjson writes "$aws_writes" '
  {
    operation: $operation, role: $role, policy: $policy,
    provider: $issuer, audience: $audience, subject: $subject, region: $region,
    max_session_duration_seconds: 3600, requested_session_duration_seconds: 900,
    regional_image_metadata: ($imageMetadata != ""), aws_writes: $writes
  }
'
