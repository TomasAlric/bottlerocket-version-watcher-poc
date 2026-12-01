# Prévia visual dos cinco cards

Abra cada PNG em tamanho original para ler os detalhes da campanha. As capturas mostram o corpo que o SDK de Adaptive Cards desenhou localmente. A execução no Teams pessoal tem uma conclusão própria no [relatório da POC](../../../validation-notifications.md).

| Cenário | Desktop · 640 px · claro | Estreito · 320 px · escuro |
| --- | --- | --- |
| Certificação aprovada | [Abrir](success-desktop.png) | [Abrir](success-estreito.png) |
| Duas combinações reprovadas | [Abrir](certification_failed-desktop.png) | [Abrir](certification_failed-estreito.png) |
| Cobertura parcial | [Abrir](partial-desktop.png) | [Abrir](partial-estreito.png) |
| Testes aprovados e falha de limpeza | [Abrir](cleanup_failed-desktop.png) | [Abrir](cleanup_failed-estreito.png) |
| Execução cancelada | [Abrir](cancelled-desktop.png) | [Abrir](cancelled-estreito.png) |

## Meio de observação

A prévia usa o SDK JavaScript da Microsoft, pacote `adaptivecards` 3.0.6, e Chromium headless 153.0.8010.12. Cada `card.json` é lido por `AdaptiveCard.parse` com versão de destino 1.2 e convertido em DOM por `AdaptiveCard.render`. Os dois HostConfig e as folhas de estilo do Designer vêm da revisão `14ec47b` do projeto AdaptiveCards. As larguras são as do espaço concedido ao cartão. O cliente de Teams controla a largura disponível, as fontes, as ações e o tema de uma publicação real. [SDK](https://www.npmjs.com/package/adaptivecards/v/3.0.6) · [HostConfig claro e escuro](https://github.com/microsoft/AdaptiveCards/tree/14ec47bea7210323245fff3308d1a83e83a59189/samples/HostConfig) · [Estilos de Teams no Designer](https://github.com/microsoft/AdaptiveCards/tree/14ec47bea7210323245fff3308d1a83e83a59189/source/nodejs/adaptivecards-designer/src/containers/teams).

Para repetir a inspeção manual, gere os cinco exemplos conforme o [guia](../../../teams-notifications.md), abra o Designer e cole o objeto de um `card.json` no editor do cartão. Selecione o host do Teams quando disponível e confira as contagens, as ações e o bloco de limpeza ao estreitar a prévia. [Designer e documentação](https://adaptivecards.microsoft.com/).

## Imagem do produto

O card usa o PNG indicado pelo projeto Bottlerocket, servido por HTTPS e selecionável na geração. Na leitura de validação, o arquivo tinha 200 × 200 px, 5.817 bytes e SHA-256 `c94c8ada7a9873599890886b90e51eb6be82b4eef50a7b921f759aa93c33b020`. O endereço do avatar é mantido pelo projeto e pode passar a servir outros bytes. A identidade da equipe aparece primeiro. O logo identifica o produto ilustrado, separado do aviso de simulação e do texto de resultado. [PNG oficial](https://avatars.githubusercontent.com/u/61023959?s=200&v=4) · [Política da marca consultada](https://github.com/bottlerocket-os/bottlerocket/blob/59b0684a040705cebc4af1658f5e16a0c528e73f/TRADEMARKS.md).

## Observações

Em 30/11/2026 (São Paulo), os cinco cenários passaram pela combinação de dois temas e duas larguras, com mais uma renderização por cenário bloqueando a requisição da imagem no navegador. Nas 25 renderizações, o SDK aceitou os cards sem diagnósticos e o texto permaneceu dentro dos limites horizontais visíveis. A conferência das capturas verificou o cabeçalho da equipe, o nome e a versão junto ao logo, o aviso de simulação e o resultado acima da cobertura. As quebras na largura estreita preservaram as contagens e os nomes de produtos. Os ícones coloridos acompanham texto na cor padrão de cada tema.

Os dois alvos reprovados aparecem com a respectiva falha. A prévia parcial apresenta seis pendências, cobertura incompleta e limpeza desconhecida. A falha de limpeza permanece visível mesmo com as 18 combinações aprovadas. O cancelamento mostra as 14 combinações sem execução. Nos 20 casos com imagem disponível, o PNG de 200 × 200 px foi desenhado a 36 × 36 px. Nos cinco casos de indisponibilidade, nome, versão, resultados e limpeza continuaram legíveis. [Prévia parcial sem imagem](partial-sem-imagem.png).

O primeiro artefato hospedado revelou truncamento a 320 px com três ações. Encurtamos o primeiro rótulo para **Execução** e renderizamos novamente a revisão corrigida, usando os mesmos links da tentativa 1. As capturas desta página mostram os três botões completos, **Execução**, **Cenário** e **Notas oficiais**. Os sete destinos distintos retornaram HTTP 200. Os cinco objetos passaram também na validação do schema oficial 1.2.0. [Run de geração usado como referência](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46556924358/attempts/1) · [Revisão das fixtures](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/tree/4a9853686b677ec30d3862878de0f2cf40c4fea5/fixtures/teams) · [Notas oficiais](https://github.com/bottlerocket-os/bottlerocket/releases/tag/v1.70.0) · [Schema do SDK](https://github.com/microsoft/AdaptiveCards/blob/14ec47bea7210323245fff3308d1a83e83a59189/schemas/1.2.0/adaptive-card.json).
