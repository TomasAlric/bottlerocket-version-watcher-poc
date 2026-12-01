# Validação da entrega

O catálogo remoto usado como referência foi lido em `c0218792d0a7ac933508a7366bf0ccc9a2bcd035`. A leitura mostrou 54 solicitações pendentes, 48 de EKS e seis de ECS, e zero eventos. A validação usa cópias locais e não inicializa o registro operacional nessa instalação. [Catálogo de referência](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/blob/c0218792d0a7ac933508a7366bf0ccc9a2bcd035/catalog.json)

A suíte determinística cobre a descoberta, janela, elegibilidade e persistência existentes. Os contratos novos exercitam seleção de backlog, snapshot de versão real do módulo, concorrência Git, identidade de instalação, resposta perdida, admissão concorrente, run e tentativa, validação de artefatos, consolidação incompleta, retenção, cleanup recuperado e reenvio isolado. Os workflows centrais e os exemplos foram verificados com actionlint. [Descoberta](aws-live-validation.md) · [Cartões renderizados](validation-notifications.md)

A verificação de anonimização incluiu nomes, conteúdo e OCR das imagens versionadas, metadados editáveis e superfícies históricas acessíveis de Git, PRs e artefatos. No escopo lido, não foram encontradas correspondências das referências organizacionais excluídas. O endereço remoto legado e a role já implantada permanecem identificadores técnicos. Registros originais continuam associados às revisões e execuções que produziram suas evidências.

A validação de software usa dados de teste, mocks de transporte e leituras das APIs públicas e autenticadas do repositório. A primeira execução de runtime no destino requer instalação dos adaptadores, credenciais e hooks reais. A confirmação de entrega operacional requer o fluxo e chat configurados pelo time. Nenhum cluster foi provisionado e nenhum POST ao Teams foi feito nesta rodada.

Nesta revisão, 89 testes passaram localmente com Python 3.12. O workflow dos cartões publicou cinco conjuntos de dados de teste com o job de envio omitido. [Geração hospedada dos cartões](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46581233874) · [Checks do pull request](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/pull/13/checks)
