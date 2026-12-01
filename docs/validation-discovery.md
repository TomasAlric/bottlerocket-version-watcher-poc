# Homologação descoberta AWS · Bottlerocket Version Watcher

**descoberta AWS concluída com PASS no escopo pessoal.** O GitHub comprovou a descoberta pública e a persistência de H61–H78. Na etapa AWS, verificou 30 AMIs públicas via OIDC e persistiu 54 solicitações únicas em `PENDING`, em cinco lotes. `WATCHER_AWS_ACTIVE=true` está ativo e o modo automático foi homologado em uma execução representativa via dispatch. [Matriz H79–H90](aws-live-validation.md) · [Evidências operacionais](evidence/aws-operational-runs.json)

## Evidências hospedadas

| Execução | Observado | Run e artefato |
|---|---|---|
| Linha de base | Em 30/11/2026 às 01:19:11 UTC, a API oficial retornou 123 releases estáveis. Janela `v1.70.0`, `v1.69.0`, `v1.68.1`. Primeiro commit na watcher-state. | [46334149959](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46334149959) |
| Reexecução | Mesma janela, zero solicitações e notificações novas, sem commit. | [46334205848](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46334205848) |
| Concorrência | Disparos manuais a dois segundos de distância. Primeiro job executou de 01:19:56Z a 01:20:07Z; segundo de 01:20:09Z a 01:20:20Z. Os dois preservaram o estado e concluíram com sucesso. | [46334234679](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46334234679) · [46334237467](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46334237467) |
| Simulação | Cinco solicitações, dois resultados simulados, três solicitações pendentes e dois eventos PREPARED. Ref produtiva preservada. | [46334277308](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46334277308) |
| Dry-run público | Leu a ref produtiva, consultou o GitHub e deixou o mesmo SHA. | [46334324704](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46334324704) |
| CI de PR | Testes determinísticos e fixture de leitura. O workflow de PR declarou apenas contents:read e nenhum passo de persistência. | [PR #1](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/pull/1) · [46334093081](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46334093081) |

A revisão dos dispatches acima é `7bb5eebe10b9c6d4753f7c8572eba2171c481915`. O estado da linha de base e dos quatro testes seguintes é `fb694edda6248b01b6d778ebd15cbc8b05fad75e`. Os seis alvos ECS foram elegíveis pela existência da variante configurada na revisão upstream. Os 12 registros de escopo EKS ficaram com elegibilidade desconhecida. Os 18 ficaram sem AMI consultada e sem solicitação. A simulação usa releases e AMIs sintéticas isoladas. [Metadados, timestamps dos jobs e resumos baixados](evidence/hosted-runs.json) · [Commit do catálogo](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/commit/fb694edda6248b01b6d778ebd15cbc8b05fad75e)

O [relatório AWS](aws-live-validation.md) adiciona H79–H90 e registra a nova fase do watcher. As evidências hospedadas desta seção são da linha de base pública.

## Matriz H61–H78

| ID | Esperado | Observado | Resultado e evidência |
|---|---|---|---|
| H61 | Consultar releases oficiais em Actions. | API pública, 123 releases e SHA no Git. | PASS · public-live [46334149959](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46334149959) |
| H62 | Paginar e ordenar SemVer, filtrando tags. | Resposta fora de ordem, drafts, RCs, tags inválidas e paginação passaram na suíte. | PASS · CI determinístico [test_sources.py](../tests/test_sources.py) |
| H63 | Janela PATCH e histórico. | Janela real inclui 1.68.1 e histórico completo. Fixture verifica 99.10.10 acima de 99.10.2. | PASS · public-live + fixture [resumos](evidence/hosted-runs.json) · [teste](../tests/test_reconcile.py) |
| H64 | Reexecutar sem mudar estado. | SHA idêntico, zero pedidos e eventos. | PASS · public-live [46334205848](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46334205848) |
| H65 | Deslocar janela após lançamento. | A fixture 99.10.11 removeu 99.10.1 da janela e manteve o histórico. | PASS · CI determinístico [test_reconcile.py](../tests/test_reconcile.py) |
| H66 | Exigir suporte padrão e evidência válida. | Cliente injetado paginou com STANDARD_SUPPORT. Fixtures recusaram suporte estendido e evidência vencida, e preservaram UNKNOWN sem fonte. | PASS · leitura AWS local + mock de API + fixture [AWS](aws-live-validation.md) · [fontes](../tests/test_sources.py) · [matriz](../tests/test_matrix.py) |
| H67 | Gerar e explicar alvos permitidos. | Matriz ECS EC2 sem Kubernetes, dois cenários EKS por minor, arquiteturas configuradas, exclusões e regiões sem evidência identificadas. | PASS · matriz AWS local + CI determinístico [AWS](aws-live-validation.md) · [test_matrix.py](../tests/test_matrix.py) |
| H68 | Reavaliar AMI ausente. | A fixture transitou de PENDING para CONFIRMED. O ensaio AWS confirmou 30 caminhos exatos no EC2. | PASS · fixture + leitura AWS local [AWS](aws-live-validation.md) · [test_matrix.py](../tests/test_matrix.py) |
| H69 | Caminho exato e identidade por AMI. | A troca em fixture gerou novo pedido e preservou o resultado anterior. A consulta AWS associou caminho exato, revisão SSM e Image ID. | PASS · mock + fixture + leitura AWS local [AWS](aws-live-validation.md) · [fontes](../tests/test_sources.py) · [reconciliação](../tests/test_reconcile.py) |
| H70 | Distinguir falhas e conservar catálogo. | Credenciais ausentes, acesso negado, parâmetro ausente, timeout, throttling e rate limit exercitados. Páginas incompletas e catálogo vazio foram recusados. O novo adaptador distingue ausência EC2 e identidade divergente. | PASS · CI determinístico [AWS](../tests/test_aws.py) · [fontes](../tests/test_sources.py) · [preservação](../tests/test_reconcile.py) |
| H71 | Recalcular após suporte ou política mudar. | Elegibilidade e histórico mudaram com a mesma janela. O limite adiou alvos em fixture e 42 combinações no primeiro ensaio AWS. | PASS · fixture + matriz AWS local [AWS](aws-live-validation.md) · [matriz](../tests/test_matrix.py) · [reconciliação](../tests/test_reconcile.py) |
| H72 | Correlacionar pedido e sucesso. | Pedido e resultado compartilham ID, digest, alvo, política e tentativa. | PASS · fixture hospedada [pedido](evidence/test-request.json) · [resultado](evidence/test-result.json) |
| H73 | Falha e ausência distintas. | Um SIMULATED_FAIL e três PENDING ao lado do sucesso simulado. | PASS · fixture hospedada [46334277308](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46334277308) |
| H74 | Recusar resultados incompatíveis. | Alterações de alvo, AMI, revisão, tentativa ou schema foram recusadas. CLI também recusou JSON malformado com código de erro. | PASS · CI determinístico + CLI local [test_contracts.py](../tests/test_contracts.py) |
| H75 | Preparar e deduplicar notificações. | Dois payloads PREPARED de resultados distintos. Replay sem mudança manteve o mesmo estado. | PASS · fixture hospedada + CI [sucesso](evidence/simulated-pass.notification.json) · [falha](evidence/simulated-fail.notification.json) |
| H76 | Serializar e recuperar conflito. | Dois jobs hospedados em sequência. Teste com Git bare injetou avanço concorrente e interrupção antes do push, preservou ambos os updates via retry e conferiu o histórico. | PASS · hospedado + Git local [runs](evidence/hosted-runs.json) · [teste](../tests/test_reconcile.py) |
| H77 | Isolar PR, dry-run e fixture. | Job de PR sem escrita, jobs de preview com leitura e ref produtiva idêntica entre as execuções. O catálogo da linha de base pública registrou zero eventos e solicitações. | PASS · hospedado [runs](evidence/hosted-runs.json) |
| H78 | Documentar interfaces e adiamentos. | Schemas v1, exemplos, responsabilidades da esteira existente e mapeamento para Flow registrados. | PASS · [guia corporativo](corporate-integration.md) · [arquitetura](architecture.md) |

## Recursos e limitações

A soma observada dos sete jobs da tabela é **80 segundos de runner**, excluindo jobs pulados e espera em fila. A medição corresponde ao tempo de execução. A linha de base usou GitHub Actions, GitHub Releases API, Contents API, Git e tokens efêmeros de job. A fase seguinte adicionou a role e a política IAM dedicadas ao acesso de leitura. Runtime corporativo, Power Automate/Teams e etapa anterior de integração ficam **DEFERRED_TO_CORPORATE_VALIDATION**. Os repositórios das POCs anteriores ficaram fora das escritas. [AWS ao vivo](aws-live-validation.md)
