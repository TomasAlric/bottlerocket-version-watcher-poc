# Operar campanhas

Use o workflow **Containers Products Certification** na branch de controle. O identificador aparece no resumo do Actions e no artefato `certification-evidence-<run_attempt>`. O subcomando Python correspondente é `PYTHONPATH=src python -m certification`, executado com o contexto confiável do job.

| Operação | Inputs e efeito |
|---|---|
| `initialize` | Inicializa o registro de certificação e registra o backlog inicial. O catálogo v1 permanece legível sem migração de IDs. |
| `preview` | Gere `plan.json` com a seleção, sem escrever estado ou disparar efeitos externos. Na campanha de release, `waiting_targets` identifica alvos da matriz que aguardam AMI ou solicitação. |
| `start` | Persista a seleção. Com dispatch habilitado, reserve e envie os lotes prontos. Com dispatch desabilitado, mantenha-os planejados. |
| `resume` | Informe `campaign`. Retome as associações conhecidas e volte a buscar artefatos quando possível. |
| `interrupt` | Informe `campaign`. Pause novos dispatches e prepare uma revisão consolidada dos resultados conhecidos. Runs já associados continuam sob a responsabilidade dos módulos. |
| `retry-dispatch` | Informe `campaign` e `batch`. Depois da janela de recuperação, reconcilia novamente e só reapresenta a mesma chave se nenhum run for encontrado. O marcador do módulo impede outra entrada em runtime para essa chave. |
| `retry-tests` | Informe `campaign` encerrada e um `operation_id` novo. Cria outra tentativa lógica com o mesmo escopo e preserva a anterior. Confira o cleanup antes de repetir testes. |
| `prepare-update` | Informe `campaign`. Prepare nova notificação somente se a evidência mudou. Uma nova execução do controlador com a mesma evidência preserva o evento anterior. |
| `notify` | Informe `event`. Entregue um evento preparado ou reapresente um estado `FAILED` ou `BLOCKED`. |
| `retry-notification` | Informe `event`. Permite reapresentar `UNKNOWN` e reserva interrompida após reconciliação manual e com deduplicação configurada no Flow. Preserva payload e ID. |
| `confirm-delivery` | Informe `event` e `evidence_url` do histórico que corrobora a publicação. Use para registrar a confirmação externa de uma tentativa aceita ou inconclusiva. |

`selection=incremental` considera mudanças materiais depois da linha de base. Uma campanha de release usa a matriz compatível dos produtos habilitados. Se a descoberta ainda não puder listar a matriz, o início aguarda os metadados necessários. O limite de 12 solicitações por coleta controla quantos pedidos o watcher emite por vez. À medida que esses pedidos ficam disponíveis, os lotes entram na campanha já aberta e o total de alvos permanece o mesmo. Um escopo acima de `max_targets_per_campaign` precisa de ajuste explícito da configuração.

`selection=backlog` exige `versions`, `requests` ou ambos, separados por espaços. Quando os dois filtros são informados, a seleção usa a interseção. As solicitações da linha de base exigem seleção explícita. Use IDs em `requests` para um escopo manual reduzido. O cartão de escopo reduzido identifica a seleção e mostra o total abrangido. Uma solicitação que já tem vaga na campanha da release é acrescentada ao mesmo ID. `selection=regression` exige `operation_id` e `versions`, aceitando `window` para toda a janela da política. O executor só recebe alvos ativos e confirmados do catálogo.

O controlador acompanha fila, aprovação, execução e conclusão pelo run registrado. Uma chamada perdida fica reservada e é reconciliada por repositório, workflow, ref, SHA, janela e chave única. O prazo do controlador encerra apenas a espera local. Uma nova passagem retoma as associações sem cancelar runs remotos. A notificação automática aguarda a definição de todos os alvos obrigatórios e o desfecho dos lotes. Um `interrupt` explícito pode preparar um resultado inconclusivo. Runs com falha, cancelamento ou timeout ainda podem fornecer evidências parciais. Se o artefato estiver ausente após a carência, o estado fica inconclusivo.

Use `resume` para incorporar solicitações prontas do catálogo e voltar a buscar artefatos. Se a matriz, a política ou uma AMI já congelada divergir, as vagas originais permanecem no escopo. Use `interrupt` para registrar o desfecho inconclusivo e uma regressão explícita para congelar as novas entradas. Se já houve aviso consolidado, execute `prepare-update` para comunicar o novo resultado. Em suspeita de duplicidade, consulte o marcador de admissão e os runs do módulo. Se nenhum run chegou a ser admitido, só use `retry-dispatch` após o prazo. Reexecuções nativas de Actions no módulo conservam a chave e são recusadas antes do runtime.

Exemplo de prévia explícita sem dispatch e sem envio, a partir de um catálogo já coletado.

```sh
gh workflow run certification.yml --ref main -f operation=preview -f selection=backlog -f versions='1.2.3'
```

Use a versão realmente presente na janela e a branch de controle configurada. O histórico do workflow, `watcher-state` e as evidências dos módulos são os pontos de recuperação. O catálogo e o registro de certificação são arquivos irmãos no mesmo branch Git. As transações preservam a outra árvore, revalidam conflitos e não precisam de force-push.
