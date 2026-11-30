# GitHub OIDC para a POC 04

A integração usa `TomasAlric/bottlerocket-version-watcher-poc`, região `sa-east-1` e a role IAM `bottlerocket-version-watcher-poc-role`. O [registro de homologação](aws-live-validation.md) informa o estado dos recursos e das verificações.

## Descoberta e configuração manual

Execute os comandos com o profile pessoal confirmado. Consulte STS, o provedor e a role localmente. Os resultados de IAM podem conter identificadores da conta. Mantenha os arquivos de política usados pela CLI em diretório temporário fora do repositório.

```sh
aws --version
aws configure list-profiles
aws sts get-caller-identity
aws iam list-open-id-connect-providers

provider_arn=$(aws iam list-open-id-connect-providers \
  --query 'OpenIDConnectProviderList[?ends_with(Arn, `oidc-provider/token.actions.githubusercontent.com`)].Arn | [0]' \
  --output text)
aws iam get-open-id-connect-provider --open-id-connect-provider-arn "$provider_arn"

role_name=bottlerocket-version-watcher-poc-role
aws iam get-role --role-name "$role_name"
```

Reutilize o provedor quando o host for `token.actions.githubusercontent.com` e a lista de audiences contiver `sts.amazonaws.com`. Se ele estiver ausente, a operação autorizada é `aws iam create-open-id-connect-provider --url https://token.actions.githubusercontent.com --client-id-list sts.amazonaws.com`. A AWS usa sua biblioteca de CAs confiáveis para o TLS e a CLI permite omitir a lista de thumbprints. Se o provedor existir com uma configuração incompatível, a configuração da POC deve aguardar revisão. [IAM OIDC e validação TLS](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_providers_create_oidc_verify-thumbprint.html)

O GitHub informa o formato de subject em `gh api repos/TomasAlric/bottlerocket-version-watcher-poc/actions/oidc/customization/sub`. Use o subject exato da `main` aprovado pelo Owner e confirmado pelo emissor. A condição usa o nome da branch completo e o job dispensa GitHub Environment. O formato imutável acrescenta IDs do proprietário e do repositório ao segmento `repo`. [Referência GitHub OIDC](https://docs.github.com/en/actions/reference/security/oidc)

A trust policy tem um único principal federado. Substitua os dois valores entre `< >` localmente ao preparar `trust.json`.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {"Federated": "<ARN_DO_PROVIDER>"},
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": {
          "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
          "token.actions.githubusercontent.com:sub": "<SUBJECT_EXATO_DA_MAIN>"
        }
      }
    }
  ]
}
```

Use os comandos de criação apenas se a role dedicada ainda estiver ausente. Quando existir, confira tags, trust, permissions boundary, lista de policies anexadas e inline policy antes de decidir se a configuração já converge.

```sh
aws iam create-role --role-name "$role_name" \
  --assume-role-policy-document file://trust.json \
  --tags Key=Project,Value=bottlerocket-version-watcher-poc Key=POC,Value=04
aws iam put-role-policy --role-name "$role_name" \
  --policy-name BottlerocketWatcherReadOnly --policy-document file://permissions.json
aws iam list-role-policies --role-name "$role_name"
aws iam list-attached-role-policies --role-name "$role_name"
aws iam get-role-policy --role-name "$role_name" --policy-name BottlerocketWatcherReadOnly

aws iam get-role --role-name "$role_name" --query Role.Arn --output text |
  gh secret set AWS_ROLE_ARN --repo TomasAlric/bottlerocket-version-watcher-poc
```

O [workflow](../.github/workflows/watcher.yml) fixa o commit oficial de `aws-actions/configure-aws-credentials` e solicita uma sessão STS de 900 segundos. IAM permite configurar o teto da role a partir de 3.600 segundos. A identidade retornada pelo STS é comparada com a conta, a role e o nome da sessão esperados. O ARN fica em `AWS_ROLE_ARN` como secret do repositório. A sessão temporária pertence ao job com `contents: read` e `id-token: write`. A persistência tem `contents: write` e recebe o artefato por ID dentro da mesma execução. [Duração de AssumeRoleWithWebIdentity](https://docs.aws.amazon.com/STS/latest/APIReference/API_AssumeRoleWithWebIdentity.html)

Com o ARN configurado, teste o dispatch na `main`. Depois de homologar, habilite o modo AWS no cron.

```sh
gh workflow run watcher.yml --ref main -f mode=aws-read-only -f dry_run=true
gh workflow run watcher.yml --ref main -f mode=aws-read-only
gh variable set WATCHER_AWS_ACTIVE --body true
```

## Remoção da role dedicada

Desative os agendamentos AWS com `gh variable set WATCHER_AWS_ACTIVE --body false` no repositório da POC. Aguarde os runs AWS em curso e remova a configuração do GitHub e a role dedicada com os comandos abaixo. Confira a propriedade da role antes da exclusão. Preserve o provedor OIDC compartilhado.

```sh
gh secret delete AWS_ROLE_ARN
aws iam delete-role-policy --role-name "$role_name" --policy-name BottlerocketWatcherReadOnly
aws iam delete-role --role-name "$role_name"
```
