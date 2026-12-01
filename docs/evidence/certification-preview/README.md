# Prévias do Adaptive Card de certificação

| Cenário | Desktop claro · 640 px | Estreito escuro · 320 px |
|---|---|---|
| Certificação aprovada | [Abrir](success-desktop.png) | [Abrir](success-estreito.png) |
| Certificação reprovada | [Abrir](certification_failed-desktop.png) | [Abrir](certification_failed-estreito.png) |
| Cobertura parcial | [Abrir](partial-desktop.png) | [Abrir](partial-estreito.png) |
| Testes aprovados e falha de limpeza | [Abrir](cleanup_failed-desktop.png) | [Abrir](cleanup_failed-estreito.png) |
| Execução cancelada | [Abrir](cancelled-desktop.png) | [Abrir](cancelled-estreito.png) |

Os cinco cards baixados do GitHub Actions foram renderizados a 320 e 640 px, nos temas claro e escuro, mais uma vez por cenário com a imagem bloqueada. As 25 renderizações passaram sem diagnósticos do SDK ou cortes horizontais de texto. O logo original de 200 × 200 px ocupou 64 × 64 px quando carregado. Os dois botões apareceram completos e os destinos responderam com HTTP 200. Os ícones distinguem os estados por cor e os rótulos mantêm a cor de texto do tema. [Geração hospedada](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46577219117/attempts/1) · [Cobertura parcial sem imagem](partial-sem-imagem.png)

A inspeção local usou o SDK JavaScript Microsoft Adaptive Cards 3.0.6, parse com alvo 1.2, Chromium 153.0.8010.12 e perfis do Teams no Designer oficial. Este registro complementa a validação pessoal anterior no Teams. [Perfis do Designer](https://github.com/microsoft/AdaptiveCards/tree/14ec47bea7210323245fff3308d1a83e83a59189/samples/HostConfig) · [Relatório](../../validation-report-poc-05a.md)
