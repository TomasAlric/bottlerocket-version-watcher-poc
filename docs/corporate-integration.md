# Contratos de integração

| Entrada ou saída | Contrato |
|---|---|
| Solicitação individual do catálogo | [test-request-v1](../schemas/test-request-v1.json) |
| Lote de certificação congelado | [certification-batch-request-v1](../schemas/certification-batch-request-v1.json) |
| Evidência operacional do executor | [certification-batch-result-v1](../schemas/certification-batch-result-v1.json) |
| Entrada consolidada do renderizador | [certification-card-input-v1](../schemas/certification-card-input-v1.json) |
| POST para o Power Automate | [certification-card-power-automate-v1](../schemas/certification-card-power-automate-v1.json) |

Os schemas [test-result-v1](../schemas/test-result-v1.json) e [notification-v1](../schemas/notification-v1.json) continuam disponíveis para dados de teste e evidências anteriores. O novo resultado operacional usa a identidade do executor e a proveniência do run corroborada pelo GitHub.

## Execução e evidência

1. O executor recebe `request_json` por `workflow_dispatch` e valida o contrato, a identidade do chamador e a revisão do workflow. Use o nome exato `Certification <batch_id>` no run.
2. A admissão atômica é feita em `refs/heads/certification-admission/<batch_id>`. Ela captura `batch_id`, digest canônico, run e tentativa. Instale o adaptador de referência para aplicar esse contrato antes de qualquer operação de runtime.
3. Os hooks do módulo consomem `module_sha` e as AMIs especificadas. Registre a revisão e AMI efetivamente consumidas. Publique o único arquivo `result.json` no artefato `certification-result-<batch_id>-<run_attempt>`, inclusive após falha de teste quando o runner ainda puder coletar evidência.
4. O coletor valida repositório, workflow, ref, SHA, run, tentativa, associação ao lote, IDs dos alvos, gates obrigatórios e digest do ZIP quando fornecido pela API. O artefato é lido como dados, com limite de tamanho. As observações de teste e cleanup pertencem ao executor autorizado.
5. A consolidação preserva cada alvo previsto. Uma ausência vira pendência ou resultado inconclusivo conforme a fase. Um run verde sozinho não produz aprovação. Retenção exige motivo e evidência de política. Recuperação exige a falha inicial de Destroy e a evidência do Janitor ou Destroy Retry. O inventário acompanha qualquer número de recursos residuais.

O Devin integra os hooks no workflow já usado pelos módulos. A configuração seleciona o módulo estável e os gates de cada cenário. A adoção da versão e eventuais mudanças em releases, tags e defaults continuam no processo de aprovação do time. [Adaptadores](module-adapters.md) · [Configuração do Power Automate](teams-notifications.md)
