# Arquitetura

```mermaid
flowchart LR
    A[Schedule ou dispatch] --> B[Consulta Releases e variantes no GitHub]
    A --> C[Fixture isolada]
    B --> D[Janela SemVer e matriz]
    B --> O[GitHub OIDC na main]
    O --> I[Role de leitura: EKS, SSM e EC2]
    I --> D
    C --> D
    D --> E[Reconciliar catálogo e contratos]
    E --> F[Resumo e artefatos]
    E --> G[Commit único na watcher-state]
    E --> H[Solicitação e resultado simulado]
    H --> N[Payload PREPARED para Power Automate ou Teams]
```

A janela contém as três maiores versões estáveis, inclusive PATCH. O histórico retém as versões que saíram da janela, as mudanças de posição e as observações anteriores de cada combinação. Novas consultas reavaliam suporte, política e disponibilidade mesmo sem nova release. Uma coleta incompleta ou vazia termina com erro. A evidência de variantes vem de código na revisão upstream associada à tag. O diretório da variante confirma que ela existe no código daquela revisão. O modo AWS combina SSM e EC2 para avaliar disponibilidade. O executor simulado produz o resultado de teste.

EKS admite apenas a variante com a mesma minor do cluster em suporte padrão na região. É uma regra conservadora. Sem evidência atual de suporte, a matriz lista o escopo EKS pendente e aguarda uma minor concreta. Managed Node Groups e Karpenter compartilham a família de imagem. A matriz ECS sobre EC2 independe do Kubernetes e usa as famílias configuradas. Disponibilidade usa um caminho SSM exato, por exemplo `/aws/service/bottlerocket/aws-ecs-2/arm64/1.2.3/image_id` para uma versão ilustrativa. Ausência de parâmetro é pendência, falta de acesso mantém a consulta como não executada, e falhas de transporte são registradas como erro. Versão do parâmetro SSM e versão do Bottlerocket são campos distintos. EC2 valida ID, arquitetura, imagem pública, publisher Amazon e estado disponível na região. A descoberta SSM permanece visível quando o EC2 ainda não confirmou a imagem.

Cada combinação guarda elegibilidade, disponibilidade e certificação separadamente. Só combinações elegíveis com AMI confirmada geram solicitações. Uma troca da imagem gera outro ID. O limite é de novas solicitações por execução. As demais recebem `DEFERRED_BY_LIMIT` e são retomadas em reconciliações posteriores. Resultados valem para a combinação e revisão testadas.

## Persistência

`watcher-state` contém um único `catalog.json` com releases, combinações, solicitações, tentativas e notificações. Os jobs obtêm código da revisão do workflow e os objetos Git do catálogo em diretório separado. O Git somente lê o arquivo regular de estado por caminho fixo. As atualizações passam por validação, formam um commit único e usam push normal. Se a ref avançar, o escritor relê e refaz a atualização com até três tentativas. Uma interrupção anterior ao push deixa a ref anterior disponível. Uma reexecução após push recomputa os dados e mantém o mesmo SHA quando a semântica é idêntica.

Agendamento e dispatch compartilham o grupo de concorrência de estado. O GitHub pode substituir disparos pendentes e atrasar schedules. Cada execução parte das fontes e do último estado disponível. A branch principal executa o reconciliador com `contents: write` somente no job de persistência. CI de PR, fixture e dry-run têm leitura. O job AWS tem OIDC e leitura de Git. O job de persistência consome o artefato da mesma execução e tem escrita de Git. O catálogo mantém o histórico dos modos operacionais e a proveniência de cada observação. A fixture tem estado isolado.

## Fontes oficiais

Consultadas em 30/11/2026 UTC. Os documentos descrevem formatos e políticas de integração. A versão observada e a revisão upstream ficam na evidência de cada execução.

- Descoberta e referência upstream. [Releases](https://github.com/bottlerocket-os/bottlerocket/releases) · [API GitHub Releases](https://docs.github.com/en/rest/releases/releases) · [Guia upstream EKS](https://github.com/bottlerocket-os/bottlerocket/blob/develop/QUICKSTART-EKS.md) · [Variantes](https://github.com/bottlerocket-os/bottlerocket/blob/develop/variants/README.md)
- Regras de suporte e disponibilidade. [DescribeClusterVersions](https://docs.aws.amazon.com/eks/latest/APIReference/API_DescribeClusterVersions.html) · [SSM para EKS](https://docs.aws.amazon.com/eks/latest/userguide/retrieve-ami-id-bottlerocket.html) · [SSM para ECS](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/ecs-bottlerocket-retrieve-ami.html)
- Hospedagem. [Eventos](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows) · [Concorrência](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency) · [GITHUB_TOKEN](https://docs.github.com/en/actions/concepts/security/github_token)
