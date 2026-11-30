# Permissões da consulta Bottlerocket

A inline policy `BottlerocketWatcherReadOnly` concede duas operações. Todas as condições regionais usam `StringEquals` para `aws:RequestedRegion=sa-east-1`.

| Operação | Escopo | Uso no watcher |
|---|---|---|
| `ssm:GetParameter` | `arn:aws:ssm:sa-east-1::parameter/aws/service/bottlerocket/*/image_id` | Lê o caminho público exato de `image_id`, sem decriptação. |
| `eks:DescribeClusterVersions` | `Resource: "*"` e região autorizada. | Consulta apenas as versões em suporte padrão. |

`sts:GetCallerIdentity` retorna a identidade do chamador sem exigir uma concessão na inline policy. `sts:AssumeRoleWithWebIdentity` pertence à trust policy. O escopo regional de EKS usa o contexto da solicitação. A operação de metadados das versões suportadas pelo EKS exige `Resource: "*"`. [GetCallerIdentity](https://docs.aws.amazon.com/STS/latest/APIReference/API_GetCallerIdentity.html) · [Ações EKS](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazonelastickubernetesservice.html) · [Ações EC2](https://docs.aws.amazon.com/service-authorization/latest/reference/list_ec2.html)

A AWS exige `Resource: "*"` para `ec2:DescribeImages` e o serviço pode devolver metadados de imagens privadas da conta ou compartilhadas com ela. O leitor usa o ID exato retornado pelo SSM, `--owners amazon`, filtra `is-public=true` e verifica a flag pública da resposta. Esses filtros pertencem ao pedido da aplicação. A política IAM regional não consegue impô-los a uma sessão da role. A integração EC2 depende da decisão do Owner sobre esse escopo de metadados. [DescribeImages](https://docs.aws.amazon.com/AWSEC2/latest/APIReference/API_DescribeImages.html) · [Autorização de parâmetros SSM](https://docs.aws.amazon.com/systems-manager/latest/userguide/ps-retrieval-authorization.html)

A verificação da role instalada usa `aws iam simulate-principal-policy` com o ARN da role, contexto `aws:RequestedRegion` e ARNs fictícios. Os casos negativos incluem outro namespace público, parâmetros privados, outra região, criação de infraestrutura, Organizations e IAM administrativo e `ec2:DescribeImages`. O simulador autorizou o parâmetro público Bottlerocket e o catálogo regional de versões do EKS. Os casos negativos retornaram `implicitDeny`. [Política instalada](../iam/permissions.json) A verificação hospedada do STS checa a trust policy, enquanto o job da `main` prova a leitura permitida. [IAM Policy Simulator](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_testing-policies.html) · [Resultados](aws-live-validation.md)
