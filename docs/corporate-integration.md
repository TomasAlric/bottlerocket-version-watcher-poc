# Integração com a certificação existente

| Documento | Versão | Campos para integração |
|---|---|---|
| [Solicitação](../schemas/test-request-v1.json) | 1 | `request_id`, `correlation_id`, digest, tentativa, alvo completo com AMI, revisão de política, suíte, módulo imutável e execução de origem. |
| [Resultado](../schemas/test-result-v1.json) | 1 | Identidade e contexto exatos da solicitação, resultado simulado, resumo e proveniência do executor. |
| [Evento para Flow](../schemas/notification-v1.json) | 1 | `event_id`, release, alvo, resultado, tentativa, pendências, cobertura parcial, links e `delivery: PREPARED`. |

Os contratos usam JSON Schema Draft 2020-12 e validações relacionais. O digest identifica o conteúdo e a tentativa. O ID de correlação agrupa tentativas do mesmo conteúdo. O replay com o mesmo resultado mantém um único evento. Uma nova AMI ou revisão muda a correlação. A fixture gera exemplos completos de `SIMULATED_PASS`, `SIMULATED_FAIL` e solicitações sem resultado no artefato. O status da versão inteira continua em aberto quando só parte da matriz foi exercitada.

Para verificar um par baixado do artefato, execute:

```sh
PYTHONPATH=src python -m watcher.contracts caminho/test-request.json caminho/test-result.json
```

O comando retorna erro para JSON inválido, schema incompatível ou resultado associado a outro alvo ou tentativa.

## Adaptação a EKS e ECS

1. O adaptador autorizado fornece observações por região de EKS DescribeClusterVersions com `versionStatus=STANDARD_SUPPORT` e SSM GetParameter pelo caminho exato. As datas delimitam a validade da observação. A publicação da AMI deixa o alvo apto a teste.
2. A esteira existente recebe a solicitação, checkout dos módulos e suíte por SHA, executa Terraform Test e TaaC/P4ALL no alvo indicado e relaciona a saída ao ID e à tentativa. A própria esteira é responsável por provisionamento, retenção, cleanup e Janitor.
3. A integração de resultado consulta a API autenticada do serviço de CI para associar repositório, workflow autorizado, run, tentativa, revisão, jobs obrigatórios, artefato e árvore do módulo. Confere a identidade da solicitação e da AMI contra o registro. O contrato simulado não autentica um executor. A expansão para resultados reais requer uma revisão de schema e do adaptador.
4. O Flow futuro valida o evento, reserva o `event_id` no seu mecanismo de deduplicação e mapeia versão, cenário, região, arquitetura, AMI, resultado e pendências para o cartão Teams. Mostra destaque para qualquer simulação e inclui links dos runs. A equipe administradora do Flow controla destino, política de retry e confirmação de entrega. Os registros desta POC permanecem `PREPARED`.

O watcher informa evidências e a decisão de adoção pertence ao time e aos gates dos módulos. O modo `aws-read-only` alimenta o catálogo com observações AWS e cria solicitações pendentes de certificação. A fixture isolada produz resultados e eventos simulados. O parâmetro público SSM identifica a AMI, e a confirmação de disponibilidade usa metadados EC2. A futura execução de runtime certifica a combinação. Runtime, recebimento de execução corporativa, entrega Teams e POC 03 ficam `DEFERRED_TO_CORPORATE_VALIDATION`.
