---
name: deploy-azure
description: Set up federated identity for Azure Container Apps, publish through GitHub Actions, and verify actual cost. Use for deployment, Container Apps, OIDC, Bicep, Azure cost, or the public endpoint.
---

# Deploy to Azure

The deployment uses `.github/workflows/deploy.yml` and `infra/main.bicep`. This skill covers one-time operator setup and the phase 8 cost check. Identity creation and role assignment require operator approval.

## Recorded decisions

| Decision | Reason | Evidence |
|---|---|---|
| GHCR registry | ACR Basic was billed daily and lacked a free tier | `infra/main.bicep` |
| SQLite on Azure Files | PostgreSQL free eligibility varied by region and expired after 12 months in the original plan | `main.bicep` |
| `maxReplicas: 1` | SMB layout does not support reliable cross-machine SQLite locks | Bicep scale block |
| `minReplicas: 0` | Scales to zero for the cost target | Bicep scale block |
| Log Analytics disabled | Ingestion is billed by volume | `comLogAnalytics` |
| Use image SHA | Each change can create a new revision | `deploy.yml` |

## 1. One-time setup

After `az login`, replace `<owner>/<repo>`. Confirm the target account and permission scope before assigning access.

```bash
ASSINATURA=$(az account show --query id -o tsv)
INQUILINO=$(az account show --query tenantId -o tsv)
REPO="<owner>/<repo>"

# GitHub assumes this identity through OIDC (briefing section 10.5).
APP=$(az ad app create --display-name copiloto-normativo-deploy --query appId -o tsv)
az ad sp create --id "$APP"

# Subscription Contributor is needed only while the workflow creates the resource group.
# For narrower access, create the group manually, grant Contributor there, and remove
# the resource-group creation step from deploy.yml.
az role assignment create \
  --assignee "$APP" --role Contributor --scope "/subscriptions/$ASSINATURA"

# Use one credential tied to the Environment subject. The `implantar` job declares
# environment: azure so every release ref can use the same credential.
az ad app federated-credential create --id "$APP" --parameters "{
  \"name\": \"github-azure\",
  \"issuer\": \"https://token.actions.githubusercontent.com\",
  \"subject\": \"repo:${REPO}:environment:azure\",
  \"audiences\": [\"api://AzureADTokenExchange\"]
}"

az provider register --namespace Microsoft.App --wait
az provider register --namespace Microsoft.OperationalInsights --wait

echo "AZURE_CLIENT_ID=$APP"
echo "AZURE_TENANT_ID=$INQUILINO"
echo "AZURE_SUBSCRIPTION_ID=$ASSINATURA"
```

Under **Settings → Environments**, create `azure`. Under **Settings → Secrets and variables → Actions**, configure:

| Type | Name | Value |
|---|---|---|
| Variable | `AZURE_CLIENT_ID` | `$APP` |
| Variable | `AZURE_TENANT_ID` | `$INQUILINO` |
| Variable | `AZURE_SUBSCRIPTION_ID` | `$ASSINATURA` |
| Variable | `AZURE_RESOURCE_GROUP` | `copiloto-normativo` |
| Variable | `AZURE_LOCATION` | `brazilsouth` |
| Secret | `GROQ_API_KEY` | Groq credential |
| Secret | `LANGFUSE_PUBLIC_KEY` | Optional, blank disables tracing |
| Secret | `LANGFUSE_SECRET_KEY` | Optional |

## 2. Publish

```bash
git tag v0.1.0 && git push origin v0.1.0
```

Alternatively use **Actions → Deploy → Run workflow**. The workflow runs lint and hermetic tests, builds and publishes the GHCR image, applies Bicep, and checks that `/saude` returns 200.

The GHCR package starts private. To publish it, go to `github.com/<owner>?tab=packages` → `copiloto-normativo` → **Package settings → Change visibility → Public**. If it must remain private, pass `registroUsuario` and `registroSenha` to Bicep. An unauthorized image pull produces `ProvisioningFailed`.

## 3. Verify cost

Phase 8 requires a measured value from Azure Cost Analysis. Open **Cost Management → Cost analysis** for the resource group. Wait 8–24 hours for billing data before interpreting a displayed R$0. Group by **Service name**. The original expectation was zero Container Apps cost within its allowance, with possible storage centavos for `/mnt/estado`. Save portal evidence before claiming a cost.

The Bicep template creates a budget alert when supplied with `emailsDoAlerta`:

```bash
az deployment group create -g copiloto-normativo -f infra/main.bicep \
  -p imagem=<image-from-last-deploy> -p groqApiKey=<key> \
  -p emailsDoAlerta='["you@example.com"]' -p tetoDoAlerta=5
```

## 4. Troubleshooting

| Symptom | Likely cause |
|---|---|
| `ProvisioningFailed` before logs | Private GHCR package or missing pull authorization |
| Replica restarts | Startup probe may be too short for the ONNX initialization |
| `/saude` says an index is absent | BCB corpus collection may have been incomplete during image build |
| SQLite `database is locked` | Check whether `maxReplicas` exceeds 1 |
| Cost rises | Verify Log Analytics and `minReplicas` |

View container logs even with Log Analytics disabled:

```bash
az containerapp logs show -g copiloto-normativo -n copilotonormativo --follow
```

## 5. Operational rules

Use `@secure()` and Container Apps secrets for sensitive inputs. Use the immutable `:<sha>` image tag. Recalculate the cost before adding infrastructure. Change the checkpointer before raising `maxReplicas`.
