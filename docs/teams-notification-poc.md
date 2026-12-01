# Cards de certificação para Containers Products

Esta POC mostra como o time leria uma campanha de certificação do Bottlerocket no Teams. Cada card identifica a simulação, contabiliza 18 combinações sintéticas e apresenta o desfecho da limpeza separadamente. A versão v1.70.0 e a duração são dados ilustrativos. Para consultar as evidências de execução, veja o [relatório](validation-report-poc-05a.md) e as [prévias](evidence/teams-preview/).

## Gerar sem webhook

Na raiz do repositório, com o ambiente Python do README ativado, execute o comando abaixo. Use um diretório de saída novo para cada rodada.

```sh
PYTHONPATH=src python -m teams_poc --scenario all --output .watcher/teams-preview
```

Os nomes aceitos são `success`, `certification_failed`, `partial`, `cleanup_failed`, `cancelled` e `all`. Cada subdiretório contém a fixture normalizada, `card.json` para abrir no Designer, `payload.json` com o corpo HTTP e `summary.md`. O terminal mostra a cobertura. O gerador funciona sem conexão ao Teams. A imagem é carregada pelo cliente na visualização.

No GitHub, abra **Actions → POC de cards do Teams → Run workflow**, escolha `main`, selecione `all` e deixe `send` desmarcado. O equivalente na CLI é

```sh
gh workflow run test-teams-notification.yml --ref main -f scenario=all -f send=false
```

Abra o resumo da execução e baixe os artefatos. No GitHub, o renderizador recebe a revisão do checkout e o link da tentativa da POC. Os botões abrem a execução de notificação, a fixture na revisão indicada e as notas oficiais. Em uma geração local, omita os metadados indisponíveis. Para referenciar uma fixture já publicada, informe `--revision` com o SHA completo. O identificador de evento acompanha a campanha em cada etapa. Uma nova tentativa tem seu próprio registro no GitHub.

## Preparar o chat pessoal

1. Abra **Workflows** no Teams da conta pessoal e procure o fluxo já configurado para o chat de teste. Para configurar um fluxo, procure o modelo **Send webhook alerts to a chat**. A Microsoft documenta o gatilho Teams e seus modelos sem exigência de Premium. A disponibilidade do aplicativo, dos modelos e dos tipos de chat depende da conta. [Configuração do modelo](https://support.microsoft.com/en-gb/workflows/send-messages-in-teams-using-incoming-webhooks)
2. Confirme o gatilho **When a Teams webhook request is received**, quem pode chamá-lo e qual chat foi selecionado. O remetente desta POC faz POST HTTPS para a URL assinada, sem token OAuth. Se a configuração existente aceitar somente usuários autenticados, registre `BLOCKED` e mantenha a autenticação escolhida. Se o modelo estiver indisponível, a prévia local e a geração hospedada continuam utilizáveis. [Autenticação e contrato do conector](https://learn.microsoft.com/en-us/connectors/teams/#when-a-teams-webhook-request-is-received)
3. No fluxo, use a ação **Post card in a chat or channel**, selecione o destino pessoal e confira o mapeamento do campo do card. Para uma ação direta, use a expressão `triggerBody()?['attachments']?[0]?['content']`. Se o modelo já percorrer `attachments`, use `item()?['content']` dentro da ação existente. Mantenha uma publicação por anexo e salve. [Ação de publicação](https://learn.microsoft.com/en-us/connectors/teams/#post-card-in-a-chat-or-channel)
4. Copie a URL do gatilho diretamente de **Workflows** para **Settings → Secrets and variables → Actions → New repository secret**, no repositório da POC. Use o nome `TEAMS_WEBHOOK_URL` e cole o valor puro. A configuração inspecionada utiliza secrets de repositório. Confirme que o destino é o chat pessoal antes do primeiro disparo. Mantenha a URL fora do terminal, de conversas, capturas e relatórios.

### Transportes

O arquivo `payload.json` é um objeto com `type: "message"` e um único elemento em `attachments`. Esse elemento contém `contentType: "application/vnd.microsoft.card.adaptive"`, `contentUrl: null` e o objeto de `card.json` em `content`. O limite interno de 20 KiB inclui o envelope e usa bytes serializados em UTF-8. A imagem permanece externa. [Exemplo de requisição Microsoft](https://learn.microsoft.com/en-us/connectors/teams/#when-a-teams-webhook-request-is-received)

Para o gatilho HTTP genérico corporativo, um possível contrato é um objeto com a propriedade obrigatória `adaptive_card` do tipo `object`. Para produzir um exemplo local a partir da mesma saída, execute

```sh
jq '{adaptive_card: .}' .watcher/teams-preview/success/card.json
```

Nesse fluxo, configure o schema de entrada correspondente e o campo do card como `triggerBody()?['adaptive_card']`. A implementação pessoal usa exclusivamente o envelope do gatilho Teams.

## Enviar e conferir uma rodada

No primeiro teste hospedado, use a implementação integrada na `main` e escolha somente `success`.

```sh
gh workflow run test-teams-notification.yml --ref main -f scenario=success -f send=true
```

Localize o run em **Actions**. Consulte o relatório de envio e procure a publicação no histórico do Power Automate na **ação de destino**, ou confira visualmente o chat. Anote o cenário, o ID do evento e a tentativa da POC. Registre a confirmação de publicação separadamente com o meio observado. Ao capturar o card, recorte dados do chat e mantenha as configurações do fluxo fora da imagem.

| Estado | Evidência |
|---|---|
| NOT_SENT | Somente geração. |
| BLOCKED | Configuração ausente, inválida ou incompatível antes do envio. |
| ACCEPTED | O gatilho retornou HTTP 2xx. A publicação ainda requer verificação. |
| DELIVERED | A ação de publicação no destino foi comprovada, ou o usuário confirmou o card no chat. |
| FAILED | O endpoint respondeu com rejeição explícita. |
| UNKNOWN | O remetente perdeu a confirmação, por exemplo por timeout. Consulte o histórico antes de decidir sobre nova tentativa. |

Após conferir o primeiro card, dispare individualmente `certification_failed`, `partial`, `cleanup_failed` e `cancelled`, aguardando o resultado de cada um. Assim a rodada soma cinco mensagens. Em uma rodada inteiramente nova, `scenario=all` com envio habilitado começa por `success` e percorre os cinco em sequência. Uma rejeição ou resultado ambíguo interrompe o lote. Não repita `all` depois do teste individual. Qualquer reenvio é uma nova decisão manual. O identificador serve para correlação e pode se repetir entre tentativas da mesma campanha.

## Identidade visual

Containers Products assina o card. O símbolo identifica o produto e o nome e a versão permanecem em texto. A URL configurável por `--image-url` aponta por padrão para o PNG oficial de 200 × 200 px, 5.817 bytes, indicado pela política do projeto. SHA-256 observado: `c94c8ada7a9873599890886b90e51eb6be82b4eef50a7b921f759aa93c33b020`. O desenho é usado em sua proporção original. [Política de marca consultada](https://github.com/bottlerocket-os/bottlerocket/blob/59b0684a040705cebc4af1658f5e16a0c528e73f/TRADEMARKS.md) · [PNG de origem](https://avatars.githubusercontent.com/u/61023959?s=200&v=4)

O layout usa o vocabulário Adaptive Cards 1.2, com texto explícito para status e ações informativas. O host controla fontes, cores, quebras e disposição de botões. Para rever o layout, abra o objeto de `card.json` no Designer. Para confirmar o resultado no Teams, consulte o chat do teste hospedado. [Hub e Designer](https://adaptivecards.microsoft.com/) · [Formatação no Teams](https://learn.microsoft.com/en-us/microsoftteams/platform/task-modules-and-cards/cards/cards-format)

## Integração posterior pelo Devin

Os contratos operacionais descrevem um alvo por vez. O resultado e o evento de fixture continuam simulados e o estado `PREPARED` registra preparação. As [fixtures agregadas](../fixtures/teams/) servem como exemplo de entrada para a apresentação. O remetente grava seu próprio `delivery-report.json`. [Contratos do watcher](corporate-integration.md)

No ambiente corporativo, o adaptador deverá receber o conjunto **previsto** da campanha e associar os resultados consolidados dos workflows existentes aos alvos e tentativas corretos. Derive cobertura desse conjunto, inclusive para combinações sem resultado. Diferencie espera de cancelamento explícito. A esteira de runtime fornecerá o desfecho independente da limpeza. Com keep-cluster, represente `KEPT` como retenção intencional e identifique responsável e prazo. Com destroy-only ou Janitor, represente `RECOVERED` quando houver evidência da recuperação e mantenha a referência à falha original.

O Devin pode aproveitar a hierarquia e o corpo do card e adaptar os campos e o aviso de simulação apenas após validar a proveniência real. A equipe definirá autenticação, envelope do fluxo, correlação, deduplicação e momento do envio após conhecer testes e cleanup. Uma falha de notificação registra um problema de entrega e preserva o resultado original da campanha. A homologação técnica alimenta a decisão de adoção, que cabe ao time. O dispatch manual continua disponível para revisar alterações visuais.
