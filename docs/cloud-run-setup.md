# Cloud Run setup (one time)

`release.yml` needs a Google Cloud project, an Artifact Registry repository, a Cloud Run
service that already exists, and keyless GitHub-to-Google authentication. This is the full
setup. Replace the values in the first block.

> These commands are written against the current `gcloud` CLI but were not run for this
> repository: there was no Google Cloud project to run them in. The rollout logic they feed
> is tested against a fake `gcloud` (`tests/test_platforms.py`) and run for real on the local
> platform (`docs/rollout-demo.md`).

```bash
PROJECT=my-project
REGION=us-central1
GITHUB_REPO=OWNER/canarydesk
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT" --format 'value(projectNumber)')

gcloud services enable run.googleapis.com artifactregistry.googleapis.com \
  iamcredentials.googleapis.com secretmanager.googleapis.com --project "$PROJECT"

# 1. Where images go.
gcloud artifacts repositories create canarydesk --repository-format docker \
  --location "$REGION" --project "$PROJECT"

# 2. Two service accounts: one the service runs as, one GitHub deploys with.
gcloud iam service-accounts create canarydesk-runtime --project "$PROJECT"
gcloud iam service-accounts create canarydesk-deployer --project "$PROJECT"
RUNTIME_SA=canarydesk-runtime@$PROJECT.iam.gserviceaccount.com
DEPLOY_SA=canarydesk-deployer@$PROJECT.iam.gserviceaccount.com

for role in roles/run.admin roles/artifactregistry.writer; do
  gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$DEPLOY_SA" --role "$role"
done
# The deployer may deploy revisions that run as the runtime account.
gcloud iam service-accounts add-iam-policy-binding "$RUNTIME_SA" \
  --member "serviceAccount:$DEPLOY_SA" --role roles/iam.serviceAccountUser --project "$PROJECT"

# 3. Keyless auth from GitHub Actions (Workload Identity Federation), limited to this repo.
gcloud iam workload-identity-pools create github --location global --project "$PROJECT"
gcloud iam workload-identity-pools providers create-oidc github --location global \
  --workload-identity-pool github --project "$PROJECT" \
  --issuer-uri https://token.actions.githubusercontent.com \
  --attribute-mapping google.subject=assertion.sub,attribute.repository=assertion.repository \
  --attribute-condition "assertion.repository == '$GITHUB_REPO'"
gcloud iam service-accounts add-iam-policy-binding "$DEPLOY_SA" --project "$PROJECT" \
  --role roles/iam.workloadIdentityUser \
  --member "principalSet://iam.googleapis.com/projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/github/attribute.repository/$GITHUB_REPO"

# 4. Only if you serve with Claude: the API key lives in Secret Manager, not in GitHub.
printf '%s' "$ANTHROPIC_API_KEY" | gcloud secrets create anthropic-api-key --data-file - --project "$PROJECT"
gcloud secrets add-iam-policy-binding anthropic-api-key --project "$PROJECT" \
  --member "serviceAccount:$RUNTIME_SA" --role roles/secretmanager.secretAccessor

# 5. Create the service once. `--no-traffic` (which every later release uses) only works on
#    an existing service, so the first revision is deployed by hand and tagged stable.
IMAGE=$REGION-docker.pkg.dev/$PROJECT/canarydesk/canarydesk
docker build -t "$IMAGE:bootstrap" . && docker push "$IMAGE:bootstrap"
gcloud run deploy canarydesk --image "$IMAGE:bootstrap" --region "$REGION" --project "$PROJECT" \
  --service-account "$RUNTIME_SA" --allow-unauthenticated --tag stable \
  --min-instances 1 --max-instances 4
```

Then, in the GitHub repository's **Settings > Secrets and variables > Actions > Variables**:

| Variable | Example |
|---|---|
| `GCP_PROJECT` | `my-project` |
| `GCP_REGION` | `us-central1` |
| `GCP_WIF_PROVIDER` | `projects/123456789/locations/global/workloadIdentityPools/github/providers/github` |
| `GCP_DEPLOY_SA` | `canarydesk-deployer@my-project.iam.gserviceaccount.com` |
| `CANARYDESK_PROVIDER` | `offline` (default) or `claude` |
| `CLOUD_RUN_SERVICE` | optional, defaults to `canarydesk` |

Create an environment called `production` (Settings > Environments) if you want a reviewer to
approve each rollout before it starts.

## How a release moves through Cloud Run

1. `gcloud run deploy --no-traffic --tag c-<sha>` creates the candidate revision with 0% of
   traffic and its own URL (`https://c-<sha>---canarydesk-....run.app`).
2. The smoke test runs against that tag URL. Customers have not seen the candidate yet.
3. `gcloud run services update-traffic --to-revisions stable=90,candidate=10`.
4. The controller compares `/metrics` from both tag URLs for the bake window.
5. Promote with `--to-revisions candidate=100`, or roll back with `--to-revisions stable=100`.
   A rolled-back revision stays deployed at 0%, so you can still open its tag URL to debug it.

## Known limits of the canary analysis on Cloud Run

`/metrics` counts requests inside one container instance. With `--max-instances` above 1, a
tag URL can reach different instances on each poll, and the counters jump around. The
controller treats a drop as a new window, which keeps it safe but makes it less precise. For
a service with real traffic, read request counts and error rates from Cloud Monitoring
(`run.googleapis.com/request_count`, filtered by revision) instead. That is the first item on
the roadmap.
