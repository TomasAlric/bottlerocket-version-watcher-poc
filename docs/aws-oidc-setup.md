# Configurar AWS OIDC para descoberta

Configure o provedor IAM para o emissor OIDC da instalação do GitHub, com audience `sts.amazonaws.com`. Na branch de controle, observe as claims de uma execução confiável e capture o subject completo, incluindo os IDs imutáveis quando emitidos. Registre somente as claims necessárias e mantenha o token fora dos logs. Use o subject observado sem curingas. [Referência OIDC do GitHub](https://docs.github.com/en/actions/reference/security/oidc)

Use uma conta autorizada, com AWS CLI v2 e `jq`. Confira `aws sts get-caller-identity` antes de executar o instalador. Os arquivos de permissões incluídos cobrem os metadados em `sa-east-1`. Expanda esse escopo exclusivamente com revisão da conta de destino. O provedor deve existir antes do instalador.

```sh
bash iam/setup-role.sh apply "$AWS_ACCOUNT_ID" "$CONFIRMED_SUBJECT" --allow-regional-image-metadata
bash iam/setup-role.sh verify "$AWS_ACCOUNT_ID" "$CONFIRMED_SUBJECT" --allow-regional-image-metadata
bash iam/setup-role.sh simulate "$AWS_ACCOUNT_ID" "$CONFIRMED_SUBJECT" --allow-regional-image-metadata
```

O default para uma role nova é `containers-products-bottlerocket-watcher`. Para verificar uma role já implantada, configure `WATCHER_ROLE_NAME` com o nome existente. Use `WATCHER_OIDC_ISSUER` quando o emissor aprovado for outro. O script compara trust exata, conta, nome, permissões e duração da sessão. Uma role existente divergente exige revisão manual. O secret `AWS_ROLE_ARN` referencia a role da instalação e o job valida o nome de role e a sessão obtidos por STS.

No workflow **Containers Products Bottlerocket Watcher**, rode `mode=aws-read-only` e `dry_run=true`. Confira o resultado STS e as leituras EKS, SSM e EC2. Verifique também a negativa da trust para uma ref fora do escopo em procedimento autorizado. Ative `WATCHER_AWS_ACTIVE=true` para selecionar a coleta com metadados no cron. [Permissões](aws-permissions.md) · [Validação histórica da descoberta](aws-live-validation.md)
