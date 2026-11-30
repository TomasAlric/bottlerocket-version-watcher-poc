# Validação AWS da POC 04

## Ensaio local anterior à instalação OIDC

Em 30/11/2026 UTC, o adaptador local leu 123 releases estáveis do GitHub e montou a janela `v1.70.0`, `v1.69.0` e `v1.68.1`. A sessão AWS local retornou EKS `1.34`, `1.35`, `1.36` e `1.37` em `STANDARD_SUPPORT` em `sa-east-1`. A combinação das três releases, quatro variantes EKS, uma ECS e duas arquiteturas produziu 30 caminhos SSM exatos. O EC2 confirmou as 30 AMIs como públicas, com arquitetura consistente, estado disponível e publisher `amazon`. Os 54 alvos da matriz incluem Managed Node Groups e Karpenter para a mesma AMI EKS. O dry-run histórico exercitou o simulador com uma política anterior. A política operacional atual cria solicitações pendentes, e a fixture exercita a simulação separadamente. [Registro das 30 AMIs observadas](evidence/aws-local-readback.json)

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

As verificações de preview, fixture e dispatch da feature realizaram zero escritas de catálogo. O dispatch que pulou o job AWS confirma apenas o filtro do workflow. H83 exige uma resposta de rejeição direta do STS para um token da feature branch.

## OIDC e instalação IAM

O PR #5 adicionou uma verificação temporária à revisão `4f28671b571325912f6fc22c84af73ef9adf0110`. Em um dispatch da `main`, o emissor confirmou `aud=sts.amazonaws.com` e o subject imutável esperado. A instalação posterior criou a role e a inline policy em duas operações de escrita com AWS CLI. A segunda execução manteve a configuração e registrou zero escritas. [PR #5](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/pull/5) · [Claims da main](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337717108) · [Trust policy](aws-oidc-setup.md)

O dispatch da branch `test/oidc-denial` obteve um subject da própria feature e enviou a solicitação diretamente ao STS. A resposta foi `AccessDenied`. Esse teste exercitou a política de confiança da role. [Rejeição por STS](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337831536)

## Dry-run AWS hospedado

O job AWS do run 46337991771 assumiu a role pela identidade OIDC da `main` e conferiu a sessão por `GetCallerIdentity`. EKS retornou quatro minors em `STANDARD_SUPPORT` e o SSM resolveu 30 caminhos públicos para as três versões da janela. O job de preview falhou depois dessa coleta porque o download por ID da action criou um subdiretório com o nome do artefato. O PR #7 ajustou a extração para o diretório esperado pelos dois consumidores do artefato. [Primeiro dry-run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337991771) · [PR #7](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/pull/7)

O reteste em `7a0eb3a463dcae31d2c62f096698342d4d8eee5c` terminou com sucesso. Às 02:00:42 UTC, a janela era `v1.70.0`, `v1.69.0` e `v1.68.1`. Foram 54 alvos elegíveis, todos com disponibilidade pendente de verificação EC2 e certificação `NOT_REQUESTED`. O dry-run produziu zero solicitações ou eventos. O SHA publicado de `watcher-state` permaneceu `a493280ba0542ec979ef84004b4671061b9fc6b6`. [Reteste 46338188611](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46338188611) · [Resumo](evidence/aws-oidc-dry-run.json)

A política inicial autorizava SSM e EKS. O dry-run com `ssm_only=true` registra os IDs resolvidos e mantém a disponibilidade EC2 pendente. A confirmação de imagem pública via EC2 é requisito para criar solicitações e persistir em modo AWS. A regressão com clientes simulados comprovou o processamento dos alvos adiados pelo limite, a preservação dos IDs e a idempotência após esgotar a fila. Os contratos restringem resultados simulados e eventos à fixture. [PR #6](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/pull/6) · [41 testes no CI](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46338134877)

## Ajuste da inline policy para consulta EC2

A autorização do Owner permitiu adicionar `ec2:DescribeImages` com `Resource: "*"` e `StringEquals` para `aws:RequestedRegion=sa-east-1`. A AWS CLI realizou um `PutRolePolicy` na política existente. O readback verificou a role, a trust policy, o provedor OIDC e as declarações anteriores de EKS e SSM. A segunda aplicação realizou zero escritas. [Readback operacional](evidence/aws-iam-operational.json) · [Permissões](aws-permissions.md)

## Consulta EC2 hospedada

Em 30/11/2026 às 02:16:06 UTC, o dry-run na revisão `f23c1cc7b6a513feec02d0754151c6345ff7eafc` confirmou 30 AMIs em `sa-east-1`. O job verificou os IDs exatos de 30 parâmetros SSM públicos e validou arquitetura, publisher Amazon, visibilidade pública, disponibilidade e ausência de depreciação vigente. A janela `v1.70.0`, `v1.69.0` e `v1.68.1` resultou em 54 alvos disponíveis. A prévia calculou 12 novas solicitações e 42 alvos adiados pela cota, com zero eventos e zero escritas no catálogo. [Dry-run EC2](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46339781318) · [Readback das 30 AMIs](evidence/aws-ec2-oidc-verification.json)

## Persistência na `watcher-state`

A primeira reconciliação criou solicitações reais em `PENDING`. Os runs sucessivos consumiram os alvos `DEFERRED_BY_LIMIT` respeitando o teto de 12 novas solicitações por execução. A verificação compara o artefato de cada run com o `catalog.json` lido no respectivo commit e verifica os IDs das solicitações e das correlações.

| Execução | Novas solicitações | Pendentes | Adiadas pela cota | Commit do catálogo |
|---|---:|---:|---:|---|
| [Lote 1](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46340117502) | 12 | 12 | 42 | `8602b110277d7940efea7613e81cce263432e513` |
| [Lote 2](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46340247811) | 12 | 24 | 30 | `cb35b950880194a7e17d00e4871a54ee43194a36` |
| [Lote 3](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46340393132) | 12 | 36 | 18 | `ff581b215a2604a1dd2d223f4df67cae5a1baaff` |
| [Lote 4](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46340506247) | 12 | 48 | 6 | `ca695e6602a616e8b05c9b87812f285d17b45c5e` |
| [Lote 5](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46340654970) | 6 | 54 | 0 | `c0218792d0a7ac933508a7366bf0ccc9a2bcd035` |
| [Reexecução](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46340796240) | 0 | 54 | 0 | `c0218792d0a7ac933508a7366bf0ccc9a2bcd035` |

O catálogo contém 123 releases e os cinco lotes cobriram os 54 alvos disponíveis, sendo 48 de EKS e seis de ECS. O readback confirmou 54 IDs de solicitação, alvos e correlações únicos. Cada solicitação ficou em `PENDING`, com tentativa 1 e resultado nulo. Os lotes preservaram o conteúdo de cada solicitação anterior e geraram zero eventos. A reexecução confirmou igualdade integral do catálogo, `semantic_change=false` e `state_written=false`. [Reexecução](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46340796240) · [Catálogo persistido](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/blob/c0218792d0a7ac933508a7366bf0ccc9a2bcd035/catalog.json)

## Ativação do modo automático

Após persistir a matriz e testar a reexecução, o repositório passou a usar `WATCHER_AWS_ACTIVE=true`. O dispatch com `mode=automatic` selecionou `aws-read-only` e os jobs de OIDC e de persistência terminaram com sucesso. O catálogo registrou 54 solicitações pendentes, zero adiadas, zero novas solicitações e zero eventos. O reconciliador reportou `state_written=false` no commit `c0218792d0a7ac933508a7366bf0ccc9a2bcd035`. [Dispatch automático](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46340964627) · [Evidências operacionais](evidence/aws-operational-runs.json)

A evidência representativa é um evento `workflow_dispatch`. O cron está configurado em `17 */6 * * *` UTC e o GitHub registrou zero eventos `schedule` durante esta rodada. Ambos os eventos usam o mesmo seletor de modo. [Configuração do workflow](../.github/workflows/watcher.yml)

## Experimentos H79–H90

| ID | Estado | Evidência |
|---|---|---|
| H79 | PASS. | O Owner confirmou a conta pessoal terminada em 9769 e STS confirmou a identidade local. |
| H80 | PASS. | A leitura IAM confirmou o provedor existente compatível com a audience `sts.amazonaws.com`, que foi reutilizado. |
| H81 | PASS. | A AWS CLI criou a role e a inline policy inicial. O ajuste posterior acrescentou a permissão de consulta EC2. O readback confirmou trust, duração, declarações efetivas e zero políticas gerenciadas. [Instalação](evidence/aws-iam-readback.json) · [Readback operacional](evidence/aws-iam-operational.json) |
| H82 | PASS. | Subject imutável confirmado antes da criação da role. OIDC assumiu a role em sessão solicitada por 900 s e `GetCallerIdentity` conferiu conta e sessão no job AWS. [Claims da main](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337717108) · [Sessão](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337991771) |
| H83 | PASS. | STS respondeu `AccessDenied` à solicitação com o token da feature. [Run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337831536) |
| H84 | PASS. | OIDC resolveu 30 de 30 caminhos públicos exatos de `image_id` em `sa-east-1`. [Dry-run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46338188611) |
| H85 | PASS. | OIDC retornou `1.34`, `1.35`, `1.36` e `1.37` em `STANDARD_SUPPORT` em `sa-east-1`. [Dry-run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46338188611) |
| H86 | PASS. | O job OIDC confirmou as 30 AMIs públicas da Amazon em `sa-east-1`, por IDs exatos obtidos do SSM. [Dry-run EC2](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46339781318) · [Escopo EC2](aws-permissions.md) |
| H87 | PASS. | O readback confirmou 54 solicitações distintas em `PENDING` para 54 alvos disponíveis, distribuídas em lotes de 12, 12, 12, 12 e 6. [Último lote](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46340654970) · [Catálogo](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/blob/c0218792d0a7ac933508a7366bf0ccc9a2bcd035/catalog.json) |
| H88 | PASS. | O simulador da role autorizou os caminhos públicos `image_id`, a consulta EKS e `DescribeImages` em `sa-east-1`. Os casos de outra região, caminhos privados ou fora do escopo, operações de criação, IAM e Organizations retornaram `implicitDeny`. [Simulador operacional](evidence/aws-iam-operational-simulation.json) |
| H89 | PASS. | O ajuste fez uma escrita na política existente. A repetição de `apply` confirmou a política efetiva com zero escritas. [Readback operacional](evidence/aws-iam-operational.json) |
| H90 | PASS em execução representativa. | Com `WATCHER_AWS_ACTIVE=true`, o dispatch automático escolheu `aws-read-only` e a reconciliação terminou com zero escritas. O evento observado foi `workflow_dispatch`. [Run automático](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46340964627) |

**Veredito AWS no escopo pessoal — PASS.** O GitHub comprovou autenticação OIDC, consulta regional EKS/SSM/EC2, persistência em lotes, deduplicação e seleção automática com a variável ativa. [Evidências operacionais](evidence/aws-operational-runs.json)

O [relatório inicial](validation-report-poc-04.md) preserva H61–H78. A disponibilidade observada fica distinta do resultado de certificação. Runtime, workflows corporativos e entrega para Power Automate ou Teams permanecem adiados.
