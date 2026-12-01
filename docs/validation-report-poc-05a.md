# Validação dos Adaptive Cards de Containers Products

## Refinamento definitivo · 01/12/2026

| Verificação | Conclusão |
|---|---|
| Contrato e geração dos cinco cenários | **PASS**. Os cinco objetos passaram no schema oficial Adaptive Cards 1.2.0. Os dois envelopes preservaram o mesmo objeto. |
| Renderização do refinamento | **PASS no renderizador local**. Vinte e cinco estados em dois temas e duas larguras, incluindo falha do logo. |
| Publicação anterior no Teams pessoal | **DELIVERED**, conforme confirmação manual do usuário pela ação **Postar cartão em um chat ou canal**. Logo, textos, separadores e botões renderizaram corretamente. |
| Entrega do refinamento ao Teams ou ao fluxo corporativo | **NOT_EXECUTED**. O dispatch hospedado usou `send=false` e omitiu o job de envio. |

A matriz sintética agora cobre sa-east-1, arm64 e x86_64, com Kubernetes 1.34, 1.35, 1.36 e 1.37 em cada cenário EKS. A contagem total é de 18 alvos (8 Managed Node Group, 8 Karpenter e 2 ECS EC2). As coberturas dos cinco cenários permanecem 18/0/0/0, 16/2/0/0, 12/0/6/0, 18/0/0/0 e 4/0/0/14. Os números representam aprovados, reprovados, pendentes e não executados, nessa ordem.

A suíte local em Python 3.12 passou com 53 testes e o workflow passou no actionlint. Os casos incluem entrada de produção com outra versão, região e matriz, além de KEPT e RECOVERED, zero residual com evidência e rejeição de zero sem inventário. A inspeção externa usou o [schema oficial 1.2.0](https://github.com/microsoft/AdaptiveCards/blob/14ec47bea7210323245fff3308d1a83e83a59189/schemas/1.2.0/adaptive-card.json).

O GitHub Actions publicou 25 arquivos, reproduzidos byte a byte em Python com a mesma URL de execução. O maior payload Teams mediu 6.076 bytes. O maior payload corporativo mediu 6.130 bytes. O artefato informou digest `sha256:c28bbb3cf3f8dabdaae7c99407e785b9a16a1c7a4c8ace0f402bfb2a0ab56494`. [Run](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46577219117) · [Cards e envelopes](evidence/certification-cards/) · [Prévias](evidence/certification-preview/)

A referência remota de watcher-state retornou `c0218792d0a7ac933508a7366bf0ccc9a2bcd035` antes e depois da geração.

## Registro original da POC 05-A

O registro abaixo descreve a rodada anterior ao teste manual confirmado pelo usuário.

| Pergunta | Conclusão | Evidência |
|---|---|---|
| Os cinco cards representam os resultados previstos? | **PASS** | Fixtures e testes relacionam cada contagem aos alvos e ao resultado de limpeza. |
| O layout é legível no meio observado? | **PASS — renderizador local** | SDK Microsoft Adaptive Cards em Chromium, com perfis de Teams do Designer. [Capturas e método](evidence/teams-preview/) |
| O chat pessoal recebeu os cards? | **BLOCKED** | A listagem de nomes de secrets do repositório não continha `TEAMS_WEBHOOK_URL`. Nenhum Environment estava configurado. Zero POSTs para o Teams e nenhuma publicação comprovada. |

## Resultados que o time veria

As 18 combinações são as mesmas em cada campanha. O cruzamento usa três produtos, duas arquiteturas e três regiões. Kubernetes aparece nos dois cenários EKS. As durações, falhas e limpezas pertencem às fixtures. Nenhum recurso de runtime foi criado ou destruído nesta validação.

| Fixture | Aprovadas | Reprovadas | Pendentes | Não executadas | Limpeza |
|---|---:|---:|---:|---:|---|
| [success](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/blob/e351a71b6dfb4dcc0c85a5ee3dff580bebb44e3e/fixtures/teams/success.json) | 18 | 0 | 0 | 0 | DESTROYED |
| [certification_failed](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/blob/e351a71b6dfb4dcc0c85a5ee3dff580bebb44e3e/fixtures/teams/certification_failed.json) | 16 | 2 | 0 | 0 | DESTROYED |
| [partial](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/blob/e351a71b6dfb4dcc0c85a5ee3dff580bebb44e3e/fixtures/teams/partial.json) | 12 | 0 | 6 | 0 | UNKNOWN |
| [cleanup_failed](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/blob/e351a71b6dfb4dcc0c85a5ee3dff580bebb44e3e/fixtures/teams/cleanup_failed.json) | 18 | 0 | 0 | 0 | FAILED |
| [cancelled](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/blob/e351a71b6dfb4dcc0c85a5ee3dff580bebb44e3e/fixtures/teams/cancelled.json) | 4 | 0 | 0 | 14 | UNKNOWN |

Em `certification_failed`, o card identifica o pod pendente no EKS Karpenter arm64 em us-east-1 e a tarefa ECS x86_64 encerrada em sa-east-1. Em `partial`, as seis combinações ECS aguardam resultado. Em `cleanup_failed`, as 18 aprovações continuam visíveis junto da ação operacional necessária. Em `cancelled`, o card contabiliza explicitamente as 14 combinações sem execução.

## Verificações locais

- A suíte inicial tinha 41 testes. A execução completa em Python 3.12.13 com `PYTHONPATH=src python -m unittest discover -s tests -v` passou em 52 testes. O `pip check` passou com as dependências do repositório.
- Os testes de apresentação exercitam contradições por alvo, determinismo, conteúdos dos cinco cenários, envelope, limite em bytes e links condicionais. A validação adicional dos cinco objetos com `jsonschema` usou o [schema oficial 1.2.0 por commit](https://github.com/microsoft/AdaptiveCards/blob/14ec47bea7210323245fff3308d1a83e83a59189/schemas/1.2.0/adaptive-card.json).
- O POST foi exercitado com mocks. HTTP 202 gerou `ACCEPTED`, HTTP 403 e 307 geraram `FAILED`, timeout gerou `UNKNOWN` e falta de configuração gerou `BLOCKED`. O lote parou no primeiro problema. A URL-canário ficou fora da saída e dos relatórios.
- O `actionlint` passou no workflow manual. A definição tem `contents: read`, checkout sem credencial persistida e jobs separados por artefato da mesma execução. Apenas o passo de envio na main referencia o secret. O job de geração e os testes do PR funcionam sem ele.
- O registro visual cobre desktop, largura estreita, temas claro e escuro e perda da imagem. A versão e o estado da campanha permanecem em texto. [Abrir a inspeção](evidence/teams-preview/)

## Leitura de referência do watcher

A árvore local estava limpa em `main` no início da inspeção, com HEAD e main remota em `0554d37ee26ab78e3c44bac3e4f2a5bde289682e`. O catálogo foi lido da referência remota `watcher-state` no commit `c0218792d0a7ac933508a7366bf0ccc9a2bcd035`, blob `9182ad2d0199f8889305175059e7b96cc55ed107`. Havia 54 solicitações com resultado ausente, 48 EKS e seis ECS em PENDING, e zero eventos. O cron havia executado com sucesso em 30/11/2026 às 19:26 UTC. [Catálogo da leitura inicial](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/blob/c0218792d0a7ac933508a7366bf0ccc9a2bcd035/catalog.json) · [Run do cron](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46495269091)

O gerador lê `fixtures/teams` e grava no diretório de saída informado. O remetente lê o artefato da POC e grava o relatório no diretório da execução. Nenhum deles chama o reconciliador, escreve em Git ou dispõe de um token com permissão de publicar no catálogo. Os contratos `notification-v1` e `test-result-v1`, os modos de coleta, o cron, o IAM e o OIDC permanecem na revisão operacional anterior.

## Evidência hospedada

O [PR de implementação #10](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/pull/10) foi integrado pelo fluxo normal, no commit `4a9853686b677ec30d3862878de0f2cf40c4fea5`. Os 52 testes passaram no [CI do PR](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46556868594) e o [CI da main](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46556922466) também passou.

O [dispatch manual na main](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46556924358/attempts/1) recebeu `scenario=all` e `send=false`. O job `generate` passou, o job `send` ficou em `skipped` e os cinco resumos registraram `NOT_SENT`. A inspeção desse primeiro artefato identificou truncamento no rótulo da execução a 320 px. O rótulo foi encurtado para **Execução** e os três botões passaram a caber por extenso. A [geração hospedada da revisão corrigida](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46557176287/attempts/1) também passou com o envio desativado. O [artefato final teams-cards-1](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46557176287/artifacts/15442639958) contém 20 arquivos. Digest do arquivo compactado informado pelo GitHub: `sha256:71f8e67c99da5d738f98a72d43a8f315064054aad3080cd8cd0d399aa3815030`.

A reprodução local com o mesmo SHA e a mesma URL do run gerou os mesmos 20 arquivos, byte a byte. Os cinco objetos baixados passaram no JSON Schema oficial 1.2 e o conteúdo de cada anexo coincidiu com `card.json`. Estas cópias do artefato preservam os exemplos após a expiração da retenção do Actions.

| Cenário | Card para o Designer | Envelope HTTP | Resumo e ID | Bytes HTTP |
|---|---|---|---|---:|
| success | [Card](evidence/teams-cards/success/card.json) | [Payload](evidence/teams-cards/success/payload.json) | [Resumo](evidence/teams-cards/success/summary.md) | 2.787 |
| certification_failed | [Card](evidence/teams-cards/certification_failed/card.json) | [Payload](evidence/teams-cards/certification_failed/payload.json) | [Resumo](evidence/teams-cards/certification_failed/summary.md) | 3.290 |
| partial | [Card](evidence/teams-cards/partial/card.json) | [Payload](evidence/teams-cards/partial/payload.json) | [Resumo](evidence/teams-cards/partial/summary.md) | 2.935 |
| cleanup_failed | [Card](evidence/teams-cards/cleanup_failed/card.json) | [Payload](evidence/teams-cards/cleanup_failed/payload.json) | [Resumo](evidence/teams-cards/cleanup_failed/summary.md) | 2.845 |
| cancelled | [Card](evidence/teams-cards/cancelled/card.json) | [Payload](evidence/teams-cards/cancelled/payload.json) | [Resumo](evidence/teams-cards/cancelled/summary.md) | 2.970 |

A [prova de bloqueio fora da main](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46556941905) pediu `success` com `send=true` na branch de implementação. O primeiro passo de `generate` rejeitou a origem antes do checkout. A conclusão `failure` era esperada para esse teste e o job `send` ficou em `skipped`.

Após essas execuções, a leitura de `refs/heads/watcher-state` devolveu novamente `c0218792d0a7ac933508a7366bf0ccc9a2bcd035`, com o mesmo blob de catálogo, 54 pendências e zero eventos. O diff da implementação contra a base também preserva os schemas, código do watcher, configuração, IAM e workflows existentes.
