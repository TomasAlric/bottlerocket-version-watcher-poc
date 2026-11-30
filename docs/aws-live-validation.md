# Validação AWS da POC 04

## Ensaio local anterior à instalação OIDC

Em 30/11/2026 UTC, o adaptador local leu 123 releases estáveis do GitHub e montou a janela `v1.70.0`, `v1.69.0` e `v1.68.1`. A sessão AWS local retornou EKS `1.34`, `1.35`, `1.36` e `1.37` em `STANDARD_SUPPORT` em `sa-east-1`. A combinação das três releases, quatro variantes EKS, uma ECS e duas arquiteturas produziu 30 caminhos SSM exatos. O EC2 confirmou as 30 AMIs como públicas, com arquitetura consistente, estado disponível e publisher `amazon`. Os 54 alvos da matriz incluem Managed Node Groups e Karpenter para a mesma AMI EKS. O dry-run histórico testou a versão anterior do simulador. A política operacional atual cria solicitações pendentes, e a fixture exercita a simulação separadamente. [Registro das 30 AMIs observadas](evidence/aws-local-readback.json)

| Família | Arquitetura | Release | AMI em `sa-east-1` |
|---|---|---|---|
| `aws-k8s-1.34` | `x86_64` | `1.70.0` | `ami-0b9b71d38f945a96e` |
| `aws-k8s-1.34` | `arm64` | `1.70.0` | `ami-08ab85d51ad76706f` |
| `aws-ecs-2` | `x86_64` | `1.70.0` | `ami-0f20bc778aa034b68` |
| `aws-ecs-2` | `arm64` | `1.70.0` | `ami-058c81526e5b2bf5f` |

O adaptador usa estes comandos de leitura. O ARN de parâmetro público observado tem o campo de conta vazio. O estado `CONFIRMED` da disponibilidade exige confirmação do SSM e do EC2.

```sh
aws eks describe-cluster-versions --region sa-east-1 --version-status STANDARD_SUPPORT
aws ssm get-parameter --region sa-east-1 --no-with-decryption \
  --name /aws/service/bottlerocket/aws-ecs-2/arm64/1.70.0/image_id
aws ec2 describe-images --region sa-east-1 --image-ids ami-058c81526e5b2bf5f \
  --owners amazon --filters Name=is-public,Values=true --include-deprecated --include-disabled
```

## Verificações no GitHub

| Verificação | Resultado |
|---|---|
| CI de pull request | 39 testes passaram. A verificação do runner confirmou ausência de credenciais AWS e de acesso ao token OIDC. [CI do PR](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46335028261) |
| Preview público na main | Preview concluído. Jobs AWS e de persistência ficaram pulados. [Run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46335083506) |
| Fixture na main | Preview determinístico concluído. Jobs AWS e de persistência ficaram pulados. [Run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46335083237) |
| Dispatch AWS na feature | Os três jobs ficaram pulados. [Run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46335134746) |

O catálogo manteve a mesma ref durante essas verificações. O dispatch que pulou o job AWS confirma apenas o filtro do workflow. H83 exige uma resposta de rejeição direta do STS para um token da feature branch.

## OIDC e instalação IAM

O PR #5 adicionou uma verificação temporária à revisão `4f28671b571325912f6fc22c84af73ef9adf0110`. Em um dispatch da `main`, o emissor confirmou `aud=sts.amazonaws.com` e o subject imutável esperado. A instalação posterior criou a role e a inline policy em duas operações de escrita com AWS CLI. A segunda execução manteve a configuração e registrou zero escritas. [PR #5](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/pull/5) · [Claims da main](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337717108) · [Trust policy](aws-oidc-setup.md)

O dispatch da branch `test/oidc-denial` obteve um subject da própria feature e enviou a solicitação diretamente ao STS. A resposta foi `AccessDenied`. Esse teste exercitou a política de confiança da role. [Rejeição por STS](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337831536)

## Dry-run AWS hospedado

O job AWS do run 46337991771 assumiu a role pela identidade OIDC da `main` e conferiu a sessão por `GetCallerIdentity`. EKS retornou quatro minors em `STANDARD_SUPPORT` e o SSM resolveu 30 caminhos públicos para as três versões da janela. O job de preview falhou depois dessa coleta porque o download por ID da action criou um subdiretório com o nome do artefato. O PR #7 ajustou a extração para o diretório esperado pelos dois consumidores do artefato. [Primeiro dry-run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337991771) · [PR #7](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/pull/7)

O reteste em `7a0eb3a463dcae31d2c62f096698342d4d8eee5c` terminou com sucesso. Às 02:00:42 UTC, a janela era `v1.70.0`, `v1.69.0` e `v1.68.1`. Foram 54 alvos elegíveis, todos com disponibilidade pendente de verificação EC2 e certificação `NOT_REQUESTED`. O dry-run produziu zero solicitações ou eventos. O SHA publicado de `watcher-state` permaneceu `a493280ba0542ec979ef84004b4671061b9fc6b6`. [Reteste 46338188611](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46338188611) · [Resumo](evidence/aws-oidc-dry-run.json)

A política atual autoriza SSM e EKS. O dry-run com `ssm_only=true` registra os IDs resolvidos e mantém a disponibilidade EC2 pendente. A confirmação de imagem pública via EC2 é requisito para criar solicitações e persistir em modo AWS. A regressão com clientes simulados comprovou o processamento dos alvos adiados pelo limite, a preservação dos IDs e a idempotência após esgotar a fila. Os contratos restringem resultados simulados e eventos à fixture. [PR #6](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/pull/6) · [41 testes no CI](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46338134877)

## Experimentos H79–H90

| ID | Estado | Evidência |
|---|---|---|
| H79 | PASS. | O Owner confirmou a conta pessoal terminada em 9769 e STS confirmou a identidade local. |
| H80 | PASS. | A leitura IAM confirmou o provedor existente compatível com a audience `sts.amazonaws.com`, que foi reutilizado. |
| H81 | PASS no escopo IAM restrito. | Role criada com uma inline policy para SSM e EKS. A leitura efetiva confirmou trust, duração, política e zero políticas gerenciadas. [Readback](evidence/aws-iam-readback.json) |
| H82 | PASS. | Subject imutável confirmado antes da criação da role. OIDC assumiu a role em sessão solicitada por 900 s e `GetCallerIdentity` conferiu conta e sessão no job AWS. [Claims da main](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337717108) · [Sessão](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337991771) |
| H83 | PASS. | STS respondeu `AccessDenied` à solicitação com o token da feature. [Run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337831536) |
| H84 | PASS. | OIDC resolveu 30 de 30 caminhos públicos exatos de `image_id` em `sa-east-1`. [Dry-run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46338188611) |
| H85 | PASS. | OIDC retornou `1.34`, `1.35`, `1.36` e `1.37` em `STANDARD_SUPPORT` em `sa-east-1`. [Dry-run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46338188611) |
| H86 | BLOCKED no job hospedado. | `DescribeImages` exige escopo regional de metadados que pode incluir AMIs privadas. A role mantém a leitura limitada a SSM e EKS. [Permissões e limitação EC2](aws-permissions.md) |
| H87 | PARTIAL. | Matriz hospedada de 54 alvos em dry-run SSM/EKS. Mock comprovou cap e deduplicação. Persistência AWS e progresso real aguardam a confirmação EC2. |
| H88 | PASS. | O simulador da role autorizou os caminhos públicos `image_id` e a consulta EKS regional. Retornou `implicitDeny` para outras regiões, caminhos privados, metadados EC2 fora do escopo, operações de criação, IAM e Organizations. [Simulador](evidence/aws-iam-simulation.json) |
| H89 | PASS. | A segunda execução de `apply` confirmou a mesma configuração com zero escritas. |
| H90 | PARTIAL. | Dispatch `mode=automatic` escolheu `public-live` com a variável ausente. O cron permanece `17 */6 * * *` UTC. A ativação AWS aguarda H86 e H87. A execução representativa foi `workflow_dispatch`. [46338027429](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46338027429) |

**Veredito AWS: PARTIAL.** A autenticação e as leituras permitidas estão homologadas no GitHub. A confirmação EC2 exige autorização para metadados regionais, e a publicação operacional depende dessa confirmação. Até a decisão do Owner, o modo automático usa `public-live`. [Teste do modo automático](evidence/aws-mode-automatic-dispatch.json)

O [relatório inicial](validation-report-poc-04.md) preserva H61–H78. A disponibilidade observada fica distinta do resultado de certificação. Runtime, workflows corporativos e entrega para Power Automate ou Teams permanecem adiados.
