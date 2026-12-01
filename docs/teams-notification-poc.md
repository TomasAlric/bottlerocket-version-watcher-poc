# Adaptive Cards de Containers Products

O renderizador gera um Adaptive Card 1.2 e dois envelopes HTTP a partir do mesmo resultado consolidado. O título e o rodapé identificam Containers Products. O símbolo oficial, de 64 px no layout, identifica Bottlerocket. O cartão mostra cobertura, Compatibility Matrix, Quality Gates, Execution Details e Infrastructure Cleanup. Somente entradas marcadas com `simulated: true` recebem o aviso visível **SIMULAÇÃO — POC pessoal**. [Política de marca](https://github.com/bottlerocket-os/bottlerocket/blob/59b0684a040705cebc4af1658f5e16a0c528e73f/TRADEMARKS.md) · [PNG oficial](https://avatars.githubusercontent.com/u/61023959?s=200&v=4) · [Referência de Adaptive Cards](https://adaptivecards.microsoft.com/)

## Gerar os exemplos

Instale as dependências do README e use um novo diretório de saída.

```sh
PYTHONPATH=src python -m teams_poc --scenario all --output .watcher/teams-preview
```

Cada subdiretório contém `fixture.json`, o objeto `card.json`, o envelope do Teams `payload.json`, o envelope do gatilho HTTP genérico `corporate-payload.json` e `summary.md`. Abra o `card.json` no Designer para visualizar. O parâmetro opcional `--image-url` aceita o endereço HTTPS do asset. O parâmetro `--run-url` informa explicitamente o destino do botão **Execução**. Em geração local, o botão aparece somente se houver um link de execução. [Cards e envelopes publicados](evidence/certification-cards/) · [Prévias](evidence/certification-preview/) · [Relatório](validation-report-poc-05a.md)

No GitHub, execute **Actions → POC de cards do Teams → Run workflow**, selecione `all` e deixe `send` desmarcado para publicar os arquivos no artefato. O workflow associa o botão **Execução** à tentativa desse dispatch. O endereço documenta a geração do exemplo.

## Teams pessoal

Use **When a Teams webhook request is received** com o fluxo do chat pessoal. O envelope contém `type: "message"` e uma lista `attachments` com um anexo de tipo `application/vnd.microsoft.card.adaptive`, `contentUrl: null` e o card em `content`. Na ação **Postar cartão em um chat ou canal**, use `triggerBody()?['attachments']?[0]?['content']`. Em um modelo que percorra `attachments`, use `item()?['content']` no loop. [Contrato do conector Teams](https://learn.microsoft.com/en-us/connectors/teams/#when-a-teams-webhook-request-is-received) · [Modelos de webhook para chat](https://support.microsoft.com/en-gb/workflows/send-messages-in-teams-using-incoming-webhooks)

O dispatch pessoal só posta com `send=true` na `main`, lê `TEAMS_WEBHOOK_URL` apenas no passo de envio e exige uma fixture identificada como simulação. Para um teste autorizado, cadastre a URL original em **Settings → Secrets and variables → Actions → New repository secret** e confira o chat no fluxo. O remetente usa HTTPS sem OAuth. Se a autenticação do fluxo exigir token de tenant, preserve a configuração do fluxo. Qualquer teste de entrega deve começar por `success` e continuar somente com os cenários restantes, sem duplicar o primeiro card na mesma rodada.

| Estado | Evidência |
|---|---|
| NOT_SENT | Geração sem envio. |
| BLOCKED | Configuração ausente, inválida ou incompatível antes do POST. |
| ACCEPTED | O gatilho respondeu com HTTP 2xx. |
| DELIVERED | A ação de publicação no destino foi comprovada ou o usuário confirmou o card no chat. |
| FAILED | Rejeição HTTP explícita. |
| UNKNOWN | Resposta inconclusiva. Confira o histórico do fluxo antes de uma nova tentativa. |

## Power Automate corporativo

1. No gatilho **When an HTTP request is received**, cole o conteúdo do [schema do envelope](../schemas/certification-card-power-automate-v1.json) em **Request Body JSON Schema**. O corpo recebido tem `schema_version`, `event_id`, `certification_id` e `adaptive_card`.
2. Adicione **Postar cartão em um chat ou canal** e selecione o destino já definido pela equipe. No campo **Cartão Adaptável**, use a expressão `triggerBody()?['adaptive_card']`. Se o campo exigir texto JSON, use `string(triggerBody()?['adaptive_card'])`.
3. Confira a ação de publicação no histórico do fluxo para correlacionar a entrega com o evento. Mantenha no GitHub Actions a consolidação, validação e renderização. O fluxo recebe e publica o card. [Ação do conector](https://learn.microsoft.com/en-us/connectors/teams/#post-card-in-a-chat-or-channel)

## Integração pelo Devin

No workflow de certificação existente, reúna os alvos previstos e associe o resultado de cada tentativa à identidade completa do alvo. Preencha o [schema da entrada](../schemas/certification-card-input-v1.json) com os resultados consolidados e forneça as URLs reais de execução, evidência e release notes em `links`. Use `simulated: false` para resultados com proveniência real. Use a CLI no job de geração, depois de instalar `requirements.txt`.

```sh
PYTHONPATH=src python -m teams_poc --input consolidated-certification.json --output out/certification
```

A saída fica em `out/certification/<certification_id>/`. Use `corporate-payload.json` no POST corporativo. O limite interno de 20 KiB se aplica aos dois envelopes completos, serializados em UTF-8. A correlação usa o `certification_id` fornecido e o `event_id` determinístico derivado dos dados. Reordenar os alvos conserva o identificador. A equipe define autenticação, deduplicação, destino, momento de envio e a política de aprovação do rollout. Um problema de notificação é registrado separadamente do resultado de certificação.

- Informe um alvo por combinação de produto, cenário, versão Kubernetes se aplicável, arquitetura e região. O gerador calcula as contagens a partir dos alvos. Use `PENDING` em campanha aberta e `NOT_RUN` para alvos encerrados sem execução. Ometir o resultado de um alvo invalida o consolidado.
- Informe o resultado agregado de cada gate conforme observado na esteira. Gate ausente aparece como **Sem evidência informada** e impede aprovação integral. Use `NOT_APPLICABLE` somente quando a política da certificação dispensar aquele gate. AMI disponível é uma evidência própria.
- Informe `cleanup.status` separadamente. Use `KEPT` para retenção intencional e associe o registro de retenção a `links.evidence`. Para `RECOVERED`, registre a falha de `destroy` e a recuperação bem-sucedida em `janitor` ou `destroy_retry`. Aponte essas observações às evidências de execução quando houver.
- Inclua `residual_resources` somente com `count` observado e `evidence_url` do inventário. A ausência do inventário omite a contagem, inclusive o zero. Duração e ambiente ausentes também são omitidos.
- As validações relacionais do Python complementam os dois schemas. A própria esteira é responsável pela proveniência de cada resultado e link. Os contratos operacionais do watcher estão detalhados no [guia de integração existente](corporate-integration.md).
