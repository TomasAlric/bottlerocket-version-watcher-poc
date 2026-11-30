# Permissões da consulta Bottlerocket

A política inline `BottlerocketWatcherReadOnly` escopa SSM ao namespace público Bottlerocket em `sa-east-1`. O campo de conta vazio corresponde ao ARN retornado pelo SSM para os parâmetros públicos consultados. EKS DescribeClusterVersions e EC2 DescribeImages exigem `Resource: "*"` e ficam condicionados à região. O adaptador usa `GetParameter` com caminho exato. As operações adicionais de leitura SSM foram previstas no escopo da POC. [Parâmetros públicos do SSM](https://docs.aws.amazon.com/systems-manager/latest/userguide/parameter-store-finding-public-parameters.html) · [Autorização do SSM](https://docs.aws.amazon.com/systems-manager/latest/userguide/ps-retrieval-authorization.html) · [Ações EKS](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazonelastickubernetesservice.html) · [Ações EC2](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazonec2.html)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadExactPublicBottlerocketParameters",
      "Effect": "Allow",
      "Action": ["ssm:GetParameter", "ssm:GetParameters"],
      "Resource": "arn:aws:ssm:sa-east-1::parameter/aws/service/bottlerocket/*",
      "Condition": {"StringEquals": {"aws:RequestedRegion": "sa-east-1"}}
    },
    {
      "Sid": "ReadPublicBottlerocketPaths",
      "Effect": "Allow",
      "Action": "ssm:GetParametersByPath",
      "Resource": [
        "arn:aws:ssm:sa-east-1::parameter/aws/service/bottlerocket",
        "arn:aws:ssm:sa-east-1::parameter/aws/service/bottlerocket/*"
      ],
      "Condition": {"StringEquals": {"aws:RequestedRegion": "sa-east-1"}}
    },
    {
      "Sid": "ReadRegionalEksVersionsAndImageMetadata",
      "Effect": "Allow",
      "Action": ["eks:DescribeClusterVersions", "ec2:DescribeImages"],
      "Resource": "*",
      "Condition": {"StringEquals": {"aws:RequestedRegion": "sa-east-1"}}
    }
  ]
}
```

O ensaio preliminar usou `aws iam simulate-custom-policy` com o JSON acima. A validação de menor privilégio da role usa `aws iam simulate-principal-policy` com o ARN da role, contexto `aws:RequestedRegion` e ARNs fictícios para parâmetros privados. As operações negativas cobrem parâmetros privados e outros namespaces, região diferente, criação de infraestrutura e administração de IAM. O simulador verifica as decisões da política de identidade. Os runs hospedados verificam o comportamento real das operações de leitura e do STS. [IAM Policy Simulator](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_testing-policies.html)
