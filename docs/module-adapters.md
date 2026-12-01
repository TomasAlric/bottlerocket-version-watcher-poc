# Adaptadores de certificação dos módulos

Copie o adaptador compatível para `.github/workflows/certify-bottlerocket.yml` do repositório executor. O exemplo EKS recebe Managed Node Groups e Karpenter. O exemplo ECS recebe EC2. Ambos iniciam um run próprio no destino e reutilizam os meios de teste e limpeza que o módulo já opera. [EKS](../examples/modules-eks/certify-bottlerocket.yml) · [ECS](../examples/modules-ecs-cluster/certify-bottlerocket.yml)

## Configurar a admissão e o checkout

No repositório do módulo, configure **Settings → Secrets and variables → Actions**.

| Variável | Valor esperado |
|---|---|
| `CERTIFICATION_DISPATCH_ACTOR` | Login do usuário de automação dono do PAT usado pelo controlador. Configure um usuário dedicado a esse caminho. |
| `CERTIFICATION_EXECUTOR_WORKFLOW` | Nome de arquivo registrado no controlador. O exemplo usa `certify-bottlerocket.yml`. |
| `CERTIFICATION_EXECUTOR_REF` | Ref completa do executor, como `refs/heads/main`. Proteja a branch ou tag e limite alterações ao workflow e aos hooks. |
| `CERTIFICATION_MODULE_REPOSITORY` | `owner/repository` do módulo selecionado pelo controlador. Quando o executor e o módulo são o mesmo repositório, use o próprio repositório. |
| `CERTIFICATION_SUITE_REVISION` | SHA completo da suíte corporativa aprovada. Use o mesmo valor na configuração central e faça os hooks executarem essa revisão. |
| `CERTIFICATION_CONTRACT_REPOSITORY` | `owner/repository` do Watcher da instalação. |
| `CERTIFICATION_CONTRACT_SHA` | SHA de 40 caracteres que contém os contratos e `examples/adapter.py` verificados. |
| `CERTIFICATION_ACCEPT_KEEP` | `true` somente quando a equipe tiver política de retenção configurada no executor. |
| `CERTIFICATION_API_VERSION` | Versão REST compatível com a instalação. O exemplo usa `2026-03-10`. |

O checkout de contratos privados em outro repositório usa `CERTIFICATION_CONTRACT_TOKEN` com Contents de leitura nesse repositório. Use `CERTIFICATION_MODULE_SOURCE_TOKEN` com Contents de leitura se o código privado do módulo estiver em outro repositório. Quando o checkout do próprio repositório é suficiente, o workflow usa o `GITHUB_TOKEN` do módulo. Credenciais de runtime são configuradas pelos mantenedores no contexto do módulo e no job `runtime` do adaptador. Mantenha as proteções e aprovações do ambiente que já autorizam Terraform e testes.

O disparo recebe `request_json`, um objeto do [schema de lote](../schemas/certification-batch-request-v1.json). O nome visível do run inclui `Certification <batch_id>`. O adaptador confirma ator, repositório, ID do repositório, workflow, ref, SHA e revisão da suíte. O job curto `admission` usa Contents de escrita no `GITHUB_TOKEN` local para criar a referência `refs/heads/certification-admission/<batch_id>` de forma atômica. A referência registra a execução que reservou o lote. Permita a criação nesse namespace pelo workflow e controle sua escrita e exclusão por política. Preserve os marcadores enquanto o controlador ainda puder reconciliar ou reapresentar o lote.

Configure a automação para um novo dispatch quando a equipe autorizar outra tentativa lógica. O comando central **retry-tests** cria um novo lote com o mesmo escopo congelado e um número maior de tentativa. A reexecução nativa do Actions tem o mesmo lote e é recusada pelo adaptador. Se o processo caiu após a admissão, inspecione a execução e o estado de runtime antes de abrir outra tentativa. Uma branch que avançou desde o planejamento exige um novo snapshot por regressão explícita na versão desejada. Uma tag protegida pode estabilizar o ref do workflow.

## Conectar a esteira existente

Acrescente dois executáveis em `.github/certification/` na revisão do workflow do módulo.

1. **`run-tests`** recebe o caminho de `request.json`, o checkout imutável `module-source` e o diretório de observações. Leia `targets` e execute o provisionamento e as verificações autorizadas para cada alvo. Passe a AMI exata e as dimensões da solicitação ao runtime. Carregue o módulo a partir de `module-source` e selecione a revisão `executor.suite_revision` pelos mecanismos da suíte existente. Grave `consumed_module_sha.txt` com o SHA de fato consumido e `targets.json` com uma lista de observações por `request_id`. Cada observação replica a identidade `target` do pedido e traz `observed_ami_id`, `outcome`, `gates` e `evidence_url`, conforme disponíveis e exigidos pelo schema. Grave as observações mesmo se algum teste retornar erro. Um exit code bem-sucedido por si só não comprova gate ou alvo.
2. **`cleanup`** recebe os mesmos argumentos. Use o state ou identificador de execução já guardado pela esteira para executar o teardown aprovado ou seguir a retenção autorizada. Escreva `cleanup.json` antes de retornar o status da operação. Use `destroy` para a operação inicial. Se houve recuperação por Janitor ou destroy-only, registre o mecanismo em `janitor` ou `destroy_retry` com URL da evidência. Para `KEPT`, exija `executor.retention=KEEP`, use as regras vigentes de keep-cluster e inclua `retention.reason` e `retention.evidence_url`. Publique `residual_resources.count` somente com URL do inventário observado.
3. **Persistência de runtime** permanece no módulo. Grave os identificadores necessários à recuperação no state ou nos artefatos já usados pelo módulo, assim que forem criados. A pasta local de observações serve para montagem de `result.json` durante o run. Se a máquina for interrompida antes de executar `cleanup`, use o Janitor ou o destroy-only existentes para recuperar os recursos. Registre o desfecho pelo procedimento do módulo.
4. **Upload** ocorre mesmo quando a etapa de testes falha, se o arquivo validado puder ser montado. O nome é `certification-result-<batch_id>-<run_attempt>` e o arquivo é `result.json`. Ausência de observações de teste produz uma lista vazia, e evidência ausente de cleanup produz `UNKNOWN`. O controlador mantém todos os alvos previstos no denominador. [Contrato operacional](../schemas/certification-batch-result-v1.json)

O job `runtime` dos exemplos falha antes de provisionar se os executáveis estiverem ausentes. Para invocar um workflow existente que já use `workflow_call`, coloque a chamada em um job dependente de `admission`, usando um `uses:` fixado por SHA. Passe o pedido e o SHA do módulo aos inputs equivalentes. Na implementação chamada, execute o cleanup no contexto autorizado e publique o resultado no contrato acima ou entregue as observações ao job de publicação via artefato da mesma execução. `workflow_call` usa o contexto do chamador e os secrets que ele repassou. O run de outro repositório é iniciado pelo `workflow_dispatch`, acompanhado por API. [Workflows reutilizáveis](https://docs.github.com/en/actions/reference/workflows-and-actions/reusing-workflow-configurations)

Os workflows de referência usam as ações de artefato do GitHub.com fixadas por SHA. Em GitHub Enterprise Server, confira as versões de upload/download suportadas pela instância e selecione as revisões aprovadas antes da ativação. Valide a resposta de dispatch, a visibilidade de runs e o download por ID no ambiente de destino. [Compatibilidade do upload](https://github.com/actions/upload-artifact#ghes-support)
