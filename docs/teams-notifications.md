# Publicar Adaptive Cards no Teams

O renderizador gera Adaptive Cards 1.2 com a identidade **Containers Products · Continuous Infrastructure Certification**. Cobertura, matriz, gates e cleanup vêm da evidência consolidada. O logo oficial é exibido a 64 px e sua URL HTTPS pode ser configurada por `image_url` no registro central. O cartão mantém o texto do produto mesmo sem imagem. [Prévias](evidence/certification-preview/) · [Política de marca Bottlerocket](https://github.com/bottlerocket-os/bottlerocket/blob/59b0684a040705cebc4af1658f5e16a0c528e73f/TRADEMARKS.md)

## Gatilho HTTP corporativo

1. No gatilho **When an HTTP request is received**, cole o [schema do envelope](../schemas/certification-card-power-automate-v1.json) em **Request Body JSON Schema**. O corpo contém `schema_version`, `event_id`, `certification_id` e `adaptive_card`. Confira um [exemplo completo do corpo](evidence/certification-cards/success/corporate-payload.json) marcado como simulação.
2. Use **Postar cartão em um chat ou canal** no grupo definido pelo time. No campo **Cartão Adaptável**, configure `triggerBody()?['adaptive_card']`. Se o conector exigir texto, configure `string(triggerBody()?['adaptive_card'])`. O GitHub Actions produz a matriz, o resultado e o layout. [Conector Microsoft Teams](https://learn.microsoft.com/en-us/connectors/teams/#post-card-in-a-chat-or-channel)
3. Para confirmação síncrona, chame a ação de publicação `Publish_card` e adicione **Response** somente após sucesso com ID de publicação presente. Responda HTTP 200 com `Content-Type: application/json` e um JSON com `status` igual a `DELIVERED`, `event_id` igual a `triggerBody()?['event_id']` e `publication_id` igual a `body('Publish_card')?['id']`. Caso o fluxo responda antes da publicação ou o conector omita o ID, consulte o histórico e use `confirm-delivery` com o link da evidência. [Operações](operations.md)
4. Guarde a URL original em `TEAMS_WEBHOOK_URL` e mantenha a autenticação exigida pelo fluxo. Onde for necessário enviar um bearer, configure o valor completo no secret `TEAMS_WEBHOOK_AUTHORIZATION` e renove pelo processo corporativo. O worker espera até 15 segundos pela resposta.

Para reenvio seguro após resposta inconclusiva, use o armazenamento de idempotência autorizado pelo time no Flow. Reserve `event_id` com unicidade antes da publicação e guarde o ID retornado pelo Teams. Uma repetição de evento já publicado devolve a mesma confirmação. Para uma reserva sem publicação confirmada, reconcilie o histórico antes de permitir outro POST. Configure `CERTIFICATION_FLOW_DEDUP=true` só depois de verificar essa proteção. A reserva Git do controlador impede concorrência local, e o estado `UNKNOWN` ou `SENDING` exige recuperação explícita.

| Estado persistido | Evidência |
|---|---|
| PREPARED | Payload congelado, aguardando envio. |
| SENDING | Tentativa reservada antes do POST. Uma interrupção pode deixar a entrega inconclusiva. |
| BLOCKED | Configuração ou validação impediu o envio. |
| ACCEPTED | Resposta HTTP 2xx sem confirmação correlacionada suficiente. |
| DELIVERED | ID de publicação em resposta correlacionada ao evento ou confirmação registrada pelo operador. |
| FAILED | Rejeição explícita do endpoint. |
| UNKNOWN | Timeout, erro sem confirmação ou resposta ambígua. Confira o histórico antes de repetir. |

## Teste isolado com envelope Teams

Gere exemplos sem credenciais.

```sh
PYTHONPATH=src python -m teams_notifications --scenario all --output .watcher/cards-test
```

**Containers Products · Cards de teste** publica os arquivos como artefatos com `send=false`. O envio de teste, quando solicitado na branch de controle, usa `TEAMS_TEST_WEBHOOK_URL`, com o gatilho **When a Teams webhook request is received** e o envelope `attachments`. Mapeie `triggerBody()?['attachments']?[0]?['content']`, ou `item()?['content']` dentro de um loop de anexos. Use um chat de teste cujo fluxo esteja configurado para esse envelope. [Gatilho Teams](https://learn.microsoft.com/en-us/connectors/teams/#when-a-teams-webhook-request-is-received)

## Gerar de forma independente

Para uma entrada já consolidada e validada, use o mesmo renderizador.

```sh
PYTHONPATH=src python -m teams_notifications --input consolidated-certification.json --output out/certification
```

O diretório de saída contém o objeto `card.json`, `corporate-payload.json`, o envelope Teams `payload.json` e um resumo. O limite interno é de 20 KiB por envelope. Matrizes extensas são resumidas visualmente e o artefato de campanha preserva os resultados completos. [Schema da entrada](../schemas/certification-card-input-v1.json) · [Integração dos módulos](module-adapters.md)
