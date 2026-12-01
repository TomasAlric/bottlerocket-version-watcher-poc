# Arquitetura

```mermaid
flowchart LR
  Upstream["Releases e variantes oficiais"] --> Watcher["Bottlerocket Watcher"]
  AWS["Metadados EKS, SSM e EC2"] --> Watcher
  Watcher --> Catalog["catalog.json em watcher-state"]
  Catalog --> Plan["Planejar e congelar campanha"]
  Plan --> Run["workflow_dispatch por lote no módulo"]
  Run --> Artifact["Artefato result.json da tentativa"]
  Artifact --> Collect["Correlacionar e consolidar"]
  Collect --> Card["Adaptive Card e envelope HTTP"]
  Card --> Flow["Power Automate → Teams"]
  Plan --> State["certification.json em watcher-state"]
  Collect --> State
  Card --> State
```

A coleta mantém o cron `17 */6 * * *` UTC e registra releases, elegibilidade por variante, evidência regional de Kubernetes, resolução exata da AMI e disponibilidade no EC2. O registro de certificação é separado e referencia as solicitações existentes. O cron de certificação faz uma passagem a cada quinze minutos quando ativado. O acompanhamento de um módulo é independente da coleta e cada escrita Git é uma transação curta com revalidação em conflito.

A campanha de release congela a matriz de combinações compatíveis dos produtos habilitados. Essa matriz inclui alvos que aguardam publicação de AMI ou emissão de solicitação. Cada descoberta pode tornar novos lotes executáveis sob o mesmo ID de campanha. Cada lote congela `workflow_ref`, a revisão do workflow, `module_ref` e `module_sha`, a suíte, a política, a retenção e os alvos. Os lotes agrupam alvos compatíveis com o mesmo executor e cenário. A configuração limita lotes concorrentes globalmente. O módulo pode reutilizar clusters conforme seus hooks e limites. Alvos e clusters são unidades distintas.

`workflow_dispatch` cria a execução independente no módulo. `workflow_call` reaproveita uma implementação no contexto do chamador, por exemplo de `example-org/reusable-workflows-containers-products`. Os secrets devem ser passados pelo chamador ou configurados no contexto que executa o job. A conclusão externa é acompanhada por REST, com artefatos vinculados ao run e à tentativa. [Workflows reutilizáveis](https://docs.github.com/en/actions/reference/workflows-and-actions/reusing-workflow-configurations) · [API de workflows](https://docs.github.com/en/rest/actions/workflows?apiVersion=2026-03-10#create-a-workflow-dispatch-event)

No estado persistente, cada tentativa de dispatch e de entrega registra a intenção antes da chamada. O adaptador remoto cria uma ref de admissão atômica no módulo para o lote. Uma referência encontrada permite recuperar o run admitido mesmo diante de respostas perdidas. A consolidação conserva o total da matriz, inclusive quando um produto termina antes de outro. O preparo automático da notificação aguarda o desfecho de todo o escopo obrigatório. Após um aviso, `prepare-update` registra nova revisão se a evidência mudou. O Power Automate recebe o card já montado.
