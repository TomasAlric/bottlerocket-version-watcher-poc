# Validação AWS da POC 04

## Primeiro ensaio de leitura

Em 30/11/2026 UTC, o adaptador local leu 123 releases estáveis do GitHub e montou a janela `v1.70.0`, `v1.69.0` e `v1.68.1`. A sessão AWS local retornou EKS `1.34`, `1.35`, `1.36` e `1.37` em `STANDARD_SUPPORT` em `sa-east-1`. A combinação das três releases, quatro variantes EKS, uma ECS e duas arquiteturas produziu 30 caminhos SSM exatos. O EC2 confirmou as 30 AMIs como públicas, com arquitetura consistente, estado disponível e publisher `amazon`. Os 54 alvos da matriz incluem Managed Node Groups e Karpenter para a mesma AMI EKS. O dry-run gerou 12 solicitações, 12 resultados simulados e 12 eventos `PREPARED`, com 42 alvos adiados pelo limite de execução. [Registro das 30 AMIs observadas](evidence/aws-local-readback.json)

| Família | Arquitetura | Release | AMI em `sa-east-1` |
|---|---|---|---|
| `aws-k8s-1.34` | `x86_64` | `1.70.0` | `ami-0b9b71d38f945a96e` |
| `aws-k8s-1.34` | `arm64` | `1.70.0` | `ami-08ab85d51ad76706f` |
| `aws-ecs-2` | `x86_64` | `1.70.0` | `ami-0f20bc778aa034b68` |
| `aws-ecs-2` | `arm64` | `1.70.0` | `ami-058c81526e5b2bf5f` |

O adaptador usa estes comandos de leitura. O ARN de parâmetro público observado tem o campo de conta vazio. O estado `CONFIRMED` da disponibilidade exige confirmação do SSM e do EC2. A coluna de certificação guarda o resultado simulado em campo próprio.

```sh
aws eks describe-cluster-versions --region sa-east-1 --version-status STANDARD_SUPPORT
aws ssm get-parameter --region sa-east-1 --no-with-decryption \
  --name /aws/service/bottlerocket/aws-ecs-2/arm64/1.70.0/image_id
aws ec2 describe-images --region sa-east-1 --image-ids ami-058c81526e5b2bf5f \
  --owners amazon --include-deprecated --include-disabled
```

## Verificações no GitHub

| Verificação | Resultado |
|---|---|
| CI de pull request | 39 testes passaram. A verificação do runner confirmou ausência de credenciais AWS e de acesso ao token OIDC. [CI do PR](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46335028261) |
| Preview público na main | Preview concluído. Jobs AWS e de persistência ficaram pulados. [Run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46335083506) |
| Fixture na main | Preview determinístico concluído. Jobs AWS e de persistência ficaram pulados. [Run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46335083237) |
| Dispatch AWS na feature | Os três jobs ficaram pulados. [Run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46335134746) |

O catálogo manteve a mesma ref durante essas verificações. O cron segue em `public-live` enquanto a homologação OIDC estiver pendente.

## Experimentos H79–H90

| ID | Estado | Evidência |
|---|---|---|
| H79 | Discovery executada. Confirmação do Owner pendente. | STS confirmou a partição `aws` e a sessão padrão. O contato corresponde ao Owner e a conta é de gerenciamento de AWS Organizations. |
| H80 | Provedor compatível identificado. | IAM retornou o host GitHub e a audience `sts.amazonaws.com`. |
| H81 | Pendente. | A consulta inicial não encontrou a role dedicada. O simulador autorizou `CreateRole`, `TagRole` e `PutRolePolicy` para a sessão local. |
| H82 | Pendente. | A configuração do GitHub informa um subject imutável. A API manteve esse formato após a solicitação do formato legado. |
| H83 | PASS no filtro do workflow. Rejeição por STS pendente. | O dispatch na feature pulou o job AWS. [Run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46335134746) |
| H84 | PASS local. OIDC pendente. | 30 parâmetros públicos exatos retornaram AMIs. |
| H85 | PASS local. OIDC pendente. | Quatro minors EKS em `STANDARD_SUPPORT`. |
| H86 | PASS local. OIDC pendente. | 30 AMIs com imagem pública, arquitetura esperada, publisher Amazon e estado disponível. |
| H87 | PASS local. Persistência AWS pendente. | 54 combinações e 12 eventos preparados no dry-run. |
| H88 | PASS na política proposta. Validação da role pendente. | `simulate-custom-policy` autorizou as cinco leituras dentro do escopo e retornou `implicitDeny` para parâmetros privados fictícios, operações de criação, IAM administrativo e outra região. [Política](aws-permissions.md) |
| H89 | Pendente. | A segunda inspeção deverá confirmar a configuração IAM convergida com zero escritas. |
| H90 | PASS no ensaio local. | O ensaio executou leituras de AWS e GitHub e simulou o runtime em Python. |

O [relatório inicial](validation-report-poc-04.md) preserva os experimentos determinísticos e as execuções anteriores. Os resultados de runtime, o envio para Power Automate ou Teams e a validação corporativa ficam fora das leituras AWS.
