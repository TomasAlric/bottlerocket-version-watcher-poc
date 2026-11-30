# Arquitetura

```mermaid
flowchart LR
    A[Cron ou dispatch na main] --> B[Releases e variantes do GitHub]
    A --> O[Job de consulta AWS com OIDC]
    O --> I[STS e leituras autorizadas em sa-east-1]
    I --> V[Artefato de observações]
    B --> D[Reconciliação da matriz]
    V --> D
    D --> G[Catálogo Git e solicitações pendentes]
    D --> F[Prévia e evidências]
    C[Fixture isolada] --> H[Resultados simulados]
    H --> N[Payload PREPARED]
```

A janela contém as três maiores versões estáveis, inclusive PATCH. O histórico retém as versões que saíram da janela, as mudanças de posição e as observações anteriores de cada combinação. Novas consultas reavaliam suporte, política e disponibilidade mesmo sem nova release. Uma coleta incompleta ou vazia termina com erro. A evidência de variantes vem de código na revisão upstream associada à tag. O diretório da variante confirma que ela existe no código daquela revisão. O coletor exige a associação do parâmetro público SSM com uma imagem pública e disponível confirmada pelo EC2. As solicitações reais registram o alvo e a revisão a certificar e ficam pendentes até a futura execução corporativa. O executor simulado é exclusivo da fixture.

EKS admite apenas a variante com a mesma minor do cluster em suporte padrão na região. É uma regra conservadora. Sem evidência atual de suporte, a matriz lista o escopo EKS pendente e aguarda uma minor concreta. Managed Node Groups e Karpenter compartilham a família de imagem. A matriz ECS sobre EC2 independe do Kubernetes e usa as famílias configuradas. Disponibilidade usa um caminho SSM exato, por exemplo `/aws/service/bottlerocket/aws-ecs-2/arm64/1.2.3/image_id` para uma versão ilustrativa. Ausência de parâmetro é pendência, falta de acesso mantém a consulta como não executada, e falhas de transporte são registradas como erro. Versão do parâmetro SSM e versão do Bottlerocket são campos distintos. EC2 valida ID, arquitetura, imagem pública, publisher Amazon e estado disponível na região. A descoberta SSM permanece distinta da confirmação EC2. O escopo IAM regional de `DescribeImages` está descrito na documentação de permissões. [Permissões AWS](aws-permissions.md)

Cada combinação guarda elegibilidade, disponibilidade e certificação separadamente. Só combinações elegíveis com AMI confirmada geram solicitações. Uma troca da imagem gera outro ID. O limite é de 12 novas solicitações por execução. O reconciliador preserva as solicitações pendentes existentes e usa a cota nos próximos alvos `DEFERRED_BY_LIMIT`. A repetição explícita cria uma nova tentativa. Resultados valem para a combinação e revisão testadas.

## Persistência

`watcher-state` contém um único `catalog.json` com releases, combinações, solicitações, tentativas e notificações. Os jobs obtêm código da revisão do workflow e os objetos Git do catálogo em diretório separado. O Git somente lê o arquivo regular de estado por caminho fixo. As atualizações passam por validação, formam um commit único e usam push normal. Se a ref avançar, o escritor relê e refaz a atualização com até três tentativas. Uma interrupção anterior ao push deixa a ref anterior disponível. Uma reexecução após push recomputa os dados e mantém o mesmo SHA quando a semântica é idêntica.

O cron `17 */6 * * *` UTC e o dispatch em modo `automatic` escolhem `aws-read-only` com `WATCHER_AWS_ACTIVE=true` e `public-live` com a variável desativada. Agendamento e dispatch compartilham o grupo de concorrência de estado. O GitHub pode substituir disparos pendentes e atrasar schedules. Cada execução parte das fontes e do último estado disponível. A branch principal executa o reconciliador com `contents: write` somente no job de persistência. CI de PR, fixture e dry-run têm leitura. O job AWS usa `id-token: write` e `contents: read` para obter a sessão temporária e coletar observações. O job de persistência recebe apenas o artefato da mesma execução por ID e usa `contents: write` sem OIDC. O consumidor do artefato confere run, revisão, política e idade antes de reconciliar. O catálogo mantém o histórico dos modos operacionais e a proveniência de cada observação. O modo restrito `ssm_only` só aceita dry-run. Verifica EKS e resolve IDs SSM, deixa EC2 como não executado e a disponibilidade como pendente. A fixture tem estado isolado.

## Fontes oficiais

Consultadas em 30/11/2026 UTC. Os documentos descrevem formatos e políticas de integração. A versão observada e a revisão upstream ficam na evidência de cada execução.

- Descoberta e referência upstream. [Releases](https://github.com/bottlerocket-os/bottlerocket/releases) · [API GitHub Releases](https://docs.github.com/en/rest/releases/releases) · [Guia upstream EKS](https://github.com/bottlerocket-os/bottlerocket/blob/develop/QUICKSTART-EKS.md) · [Variantes](https://github.com/bottlerocket-os/bottlerocket/blob/develop/variants/README.md)
- Regras de suporte e disponibilidade. [DescribeClusterVersions](https://docs.aws.amazon.com/eks/latest/APIReference/API_DescribeClusterVersions.html) · [SSM para EKS](https://docs.aws.amazon.com/eks/latest/userguide/retrieve-ami-id-bottlerocket.html) · [SSM para ECS](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/ecs-bottlerocket-retrieve-ami.html)
- Hospedagem. [Eventos](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows) · [Concorrência](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency) · [GITHUB_TOKEN](https://docs.github.com/en/actions/concepts/security/github_token) · [GitHub OIDC](https://docs.github.com/en/actions/reference/security/oidc) · [AssumeRoleWithWebIdentity](https://docs.aws.amazon.com/STS/latest/APIReference/API_AssumeRoleWithWebIdentity.html)
