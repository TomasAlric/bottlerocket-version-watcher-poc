# Containers Products · Bottlerocket Watcher

O Bottlerocket Watcher descobre releases estáveis e AMIs públicas, planeja certificações nos repositórios dos módulos e consolida os resultados para informar a adoção. O GitHub Actions renderiza o Adaptive Card **Continuous Infrastructure Certification** e prepara o envio ao Power Automate para publicação no Teams.

- **Descoberta** consulta fontes oficiais, suporte regional de EKS, SSM por caminho exato e disponibilidade de imagem por EC2. O catálogo mantém uma janela configurável de três releases por padrão. Os estados de publicação, elegibilidade, AMI e execução são independentes.
- **Certificação** congela o escopo por release, dispara lotes nos módulos autorizados e correlaciona cada execução e artefato com a solicitação. O runtime e o cleanup pertencem aos módulos.
- **Notificação** agrega a matriz inteira, incluindo alvos sem resultado. Persiste o evento e o estado de entrega. A aprovação técnica é uma evidência para a decisão de adoção pelo time.

## Começar

Use Git e Python 3.12. A coleta regional requer AWS CLI v2, credenciais apropriadas e configuração AWS OIDC quando hospedada.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
PYTHONPATH=src .venv/bin/python -m watcher --mode fixture --dry-run --output .watcher/discovery-test
PYTHONPATH=src .venv/bin/python -m teams_notifications --scenario all --output .watcher/cards-test
```

Os dois comandos de exemplo usam dados de teste em diretórios novos. Para consultar releases oficiais sem AWS, execute `python -m watcher --mode public-live --dry-run --output .watcher/public-live` com `PYTHONPATH=src`. A leitura hospedada com AWS usa OIDC e separa a coleta da persistência do catálogo.

## Configurar e operar

1. Siga o [runbook de instalação](docs/deployment.md) para habilitar a coleta AWS, inicializar o estado e selecionar os repositórios autorizados.
2. Cadastre produtos, gates e limites em [certification.json](config/certification.json), e mantenha a política de descoberta em [watcher.json](config/watcher.json). Instale o adaptador de referência com os hooks reais no repositório de cada módulo. [Arquitetura](docs/architecture.md) · [Contratos e integração](docs/corporate-integration.md) · [Adaptadores](docs/module-adapters.md)
3. Use **Containers Products Certification** para prévia, início, retomada ou entrega específica. Dispatch e envio começam desabilitados. [Runbook de operações](docs/operations.md) · [Power Automate e Teams](docs/teams-notifications.md)

[Validação da entrega](docs/validation.md) · [Validação da descoberta](docs/aws-live-validation.md) · [Validação dos cartões](docs/validation-notifications.md) · [Migração opcional do endereço](docs/repository-migration.md)
