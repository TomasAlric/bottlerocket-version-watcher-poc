# Bottlerocket Version Watcher

POC pública que descobre releases estáveis oficiais, mantém uma janela global por SemVer e calcula o que pode ser testado para EKS e ECS sobre EC2. A publicação de uma release, a elegibilidade da combinação, a disponibilidade de AMI e o resultado do teste são registros independentes.

| Modo | Fonte e saída |
|---|---|
| `public-live` | GitHub Releases e variantes do código upstream na revisão publicada. Consultas EKS, SSM e EC2 ficam `NOT_EXECUTED`. |
| `fixture` | Dados sintéticos e resultado simulado. O workflow usa um job de leitura, com artefato separado do catálogo real. |
| `aws-read-only` | GitHub Releases, suporte EKS, parâmetros públicos exatos e metadados EC2. Usa AWS CLI localmente e OIDC no GitHub. As AMIs disponíveis geram solicitações `PENDING` para a futura certificação. |

## Executar localmente

Pré-requisitos: Python 3.12 e Git. O modo AWS também usa AWS CLI v2 e uma sessão autorizada a consultar as fontes públicas. A árvore do projeto deve ter pelo menos um commit para registrar a revisão de código.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
PYTHONPATH=src .venv/bin/python -m watcher --mode fixture --dry-run --output .watcher/fixture
PYTHONPATH=src .venv/bin/python -m watcher --mode public-live --dry-run --output .watcher/live
PYTHONPATH=src .venv/bin/python -m watcher --mode aws-read-only --dry-run --output .watcher/aws
```

Use um diretório de saída novo a cada execução. A configuração fica em [watcher.json](config/watcher.json). A região inicial é `sa-east-1`, com `x86_64` e `arm64`. EKS usa Managed Node Groups e Karpenter como cenários consumidores. ECS usa EC2 e a família `aws-ecs-2`. NVIDIA e FIPS exigem opt-in. Para informar um módulo, use `"module": {"repository": "owner/repo", "revision": "<SHA de commit completo já resolvido>"}` e confira a revisão no repositório de origem. Apenas referências imutáveis são aceitas na política.

## Executar no GitHub

```sh
gh workflow run watcher.yml --ref main -f mode=automatic -f dry_run=true
gh workflow run watcher.yml --ref main -f mode=aws-read-only
gh workflow run watcher.yml --ref main -f mode=aws-read-only -f dry_run=true -f ssm_only=true
gh workflow run watcher.yml --ref main -f mode=public-live -f dry_run=true
gh workflow run watcher.yml --ref main -f mode=fixture
```

O agendamento é `17 */6 * * *` UTC. Neste repositório, `WATCHER_AWS_ACTIVE=true` faz o cron e o dispatch com `mode=automatic` selecionar `aws-read-only`. Com a variável desativada, o seletor usa `public-live`. Um dispatch também pode selecionar o modo explicitamente. O job de leitura AWS assume a role por OIDC por 900 segundos e publica um artefato de observações. O coletor verifica a disponibilidade de cada ID obtido pelo caminho público exato do SSM com `DescribeImages`, usando filtros de AMI pública e publisher Amazon em `sa-east-1`. A escrita do catálogo ocorre em outro job com `GITHUB_TOKEN`. Use `retry_request_id` com o ID completo de uma solicitação corrente quando houver uma AMI resolvida e o alvo ainda for elegível. O mesmo pedido de repetição produz apenas uma nova tentativa no catálogo operacional. No modo fixture, informe o ID gerado pela fixture com a mesma revisão da política e da suíte para reproduzir a tentativa isoladamente. O fluxo usa o `GITHUB_TOKEN` de cada job. Um erro fica no resumo e conserva o catálogo anterior.

Abra o resumo do run e baixe o artefato `watcher-evidence`. O `run-summary.json` mostra fonte, hora UTC, revisão, janela, contagens e SHA persistido. Cada `requests/<id>/` inclui `test-request.json`. Na fixture, as tentativas simuladas também geram `test-result.json` e notificações locais `PREPARED`. Os alvos AWS confirmados ficam pendentes de certificação. O reconciliador emite até 12 novas solicitações por execução e retoma os alvos `DEFERRED_BY_LIMIT` no próximo lote. Consulte o catálogo operacional na branch [watcher-state](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/tree/watcher-state).

- [Arquitetura e fontes](docs/architecture.md)
- [Contratos e integração corporativa](docs/corporate-integration.md)
- [Homologação H61–H90](docs/validation-report-poc-04.md)
- [Configuração AWS OIDC](docs/aws-oidc-setup.md) · [Permissões](docs/aws-permissions.md) · [Validação ao vivo](docs/aws-live-validation.md)
- [Cards de certificação simulada para o Teams (POC 05-A)](docs/teams-notification-poc.md) · [Evidências e limites da validação](docs/validation-report-poc-05a.md)
