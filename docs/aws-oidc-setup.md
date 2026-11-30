# GitHub OIDC para a POC 04

A integração usa a conta pessoal terminada em 9769 autorizada pelo Owner, a região `sa-east-1` e a role IAM `bottlerocket-version-watcher-poc-role`. O provedor existente atende o emissor `https://token.actions.githubusercontent.com` e já tem a audience `sts.amazonaws.com` cadastrada. Sua configuração é compartilhada e fica fora da operação de instalação. [Validação](aws-live-validation.md)

## Descoberta e configuração

Confira a conta retornada por `aws sts get-caller-identity`. Consulte o provedor existente com AWS CLI e confirme o subject de um token emitido em um run da `main`. Inspecione somente as claims necessárias, como emissor, audience, subject e ref. O run da `main` emitiu o subject abaixo antes da criação da role. Ele registrou as claims selecionadas sem publicar o token. [Run 46337717108](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337717108) · [Referência GitHub OIDC](https://docs.github.com/en/actions/reference/security/oidc)

```text
repo:TomasAlric@82914085/bottlerocket-version-watcher-poc@1477219629:ref:refs/heads/main
```

A trust policy efetiva tem um único principal federado. O exemplo exibe o identificador da conta com o prefixo omitido.

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": {
      "Federated": "arn:aws:iam::<conta-pessoal-terminada-em-9769>:oidc-provider/token.actions.githubusercontent.com"
    },
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {
      "StringEquals": {
        "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
        "token.actions.githubusercontent.com:sub": "repo:TomasAlric@82914085/bottlerocket-version-watcher-poc@1477219629:ref:refs/heads/main"
      }
    }
  }]
}
```

A instalação com AWS CLI criou a role e a inline policy `BottlerocketWatcherReadOnly`. Após autorização do Owner, `PutRolePolicy` adicionou apenas a declaração regional de EC2. O readback comparou a role, a trust policy, o provedor e as declarações de EKS e SSM com a configuração anterior. A repetição do ajuste registrou zero escritas. [Readback operacional](evidence/aws-iam-operational.json) · [Permissões](aws-permissions.md)

A configuração versionada fica em [iam/setup-role.sh](../iam/setup-role.sh), [iam/permissions.json](../iam/permissions.json) e [iam/permissions-ec2.json](../iam/permissions-ec2.json). A opção `--allow-regional-image-metadata` inclui `ec2:DescribeImages` em `sa-east-1` no readback e no simulador. Use a conta completa e o subject confirmado pelo run da `main` ao aplicar ou verificar a configuração.

```sh
bash iam/setup-role.sh apply "$aws_account_id" "$verified_main_subject" --allow-regional-image-metadata
bash iam/setup-role.sh verify "$aws_account_id" "$verified_main_subject" --allow-regional-image-metadata
bash iam/setup-role.sh simulate "$aws_account_id" "$verified_main_subject" --allow-regional-image-metadata
```

O [workflow](../.github/workflows/watcher.yml) usa o commit fixado de `aws-actions/configure-aws-credentials` com sessão STS de 900 segundos. A configuração IAM de duração máxima da role aceita a partir de 3.600 segundos. Assim, os 900 segundos valem para o pedido do workflow. Uma sessão solicitada em outro workflow confiável da `main` fica sujeita ao teto IAM. A identidade retornada por STS é verificada contra conta, role e nome esperado da sessão. [Duração de AssumeRoleWithWebIdentity](https://docs.aws.amazon.com/STS/latest/APIReference/API_AssumeRoleWithWebIdentity.html) · [Teto da role IAM](https://docs.aws.amazon.com/IAM/latest/APIReference/API_UpdateRole.html)

O secret de repositório `AWS_ROLE_ARN` fornece o identificador da role. As credenciais temporárias pertencem ao job com `contents: read` e `id-token: write`. A persistência tem `contents: write` e recebe o artefato por ID dentro da mesma execução. O workflow e o STS verificam a origem da autenticação. A verificação temporária chamou `AssumeRoleWithWebIdentity` com um token emitido para `test/oidc-denial`. O STS devolveu `AccessDenied`. [Run 46337831536](https://github.com/TomasAlric/bottlerocket-version-watcher-poc/actions/runs/46337831536)

## Execução representativa

```sh
gh workflow run watcher.yml --ref main -f mode=aws-read-only -f dry_run=true
gh workflow run watcher.yml --ref main -f mode=automatic -f dry_run=true
```

O dry-run completo confirma OIDC, STS, EKS, SSM e EC2. Use `ssm_only=true` para uma prévia que deixa EC2 como não executado. A variável `WATCHER_AWS_ACTIVE=true` seleciona o modo AWS no cron `17 */6 * * *` UTC. Um dispatch com `mode=automatic` exercita o mesmo seletor, identificando o run como `workflow_dispatch`. Um evento `schedule` aparece separadamente na evidência. O [relatório de validação](aws-live-validation.md) registra separadamente os eventos observados. [Eventos de GitHub Actions](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)
