# Gmail push notifications (Rinkai Seminar entry and exit emails)

[🇯🇵 日本語版](gmail-push.ja.md)

Emails with the Gmail label `Family/臨海セミナー入退室連絡` are sent to LINE as soon as they arrive.
This is separate from the scheduled workflow (`gmail-to-line-notification.yml`), which keeps running unchanged.

## How it works

```text
Gmail (users.watch, only the label)
  → Pub/Sub topic
  → push subscription (OIDC token of a dedicated service account)
  → Cloud Run (src/gmail_push_receiver.py, no unauthenticated calls)
  → LINE
```

- The content of a push is not used. Every push only makes the receiver search for unread emails with the label.
  It sends all of them to LINE, oldest first, and marks each one as read after it was sent.
  No database is needed, and a repeated push sends nothing twice.
- The same email can still arrive twice in two rare cases, because nothing but the unread state is shared:
  - LINE accepted the email, but Gmail failed to mark it as read. The error is logged, and the next push sends the email again.
  - Two instances handled a push at the same time. Cloud Run can briefly run more instances than `--max-instances`,
    and during a deployment the old and the new revision can both be running.
- An email that could not be sent to LINE stays unread, and the receiver answers with 500. Pub/Sub then sends the push again.
- The LINE message has the same form as the scheduled notification: subject, sender and the first 500 characters of the body.
  When the email has no plain text part, Gmail's own summary of the email (`snippet`) is sent as the body.
- LINE receives the messages on the same channel and user as the scheduled notification.
- The logs contain message IDs, the stage that failed and the type of the exception. They never contain the subject, the body
  or the message of an exception, because the message of an OAuth error can contain the refresh token.
- A watch expires after 7 days. The workflow `Renew Gmail Watch` (`renew-gmail-watch.yml`) calls `users.watch` once a day.
  When a scheduled renewal fails, it sends a Discord notification to `DISCORD_WEBHOOK_URL`, every time.
- Gmail sends one notification right after every successful `users.watch` call.
  So the receiver also runs once a day after the renewal, and picks up an email whose notification was lost.

## Delay and cost

**Delay**: usually a few seconds to about 15 seconds from arrival in Gmail to the LINE message.
Google states that Pub/Sub typically delivers the notification within a few seconds.
A cold start of Cloud Run (the service scales to zero) adds a few seconds.
Google also states that in rare situations notifications are delayed or dropped.
A dropped notification is made up for by the next push, at the latest by the daily renewal.

**Cost**: expected to stay within the free tier, so 0 yen a month. The numbers are the monthly free tier as of December 2026.
Check the [free tier page](https://cloud.google.com/free/docs/free-cloud-features) for changes.

| Service | Free tier | Expected use |
| --- | --- | --- |
| Cloud Run (request-based billing) | 2 million requests, 180,000 vCPU-seconds, 360,000 GB-seconds | A few hundred requests of a few seconds each |
| Pub/Sub | 10 GiB of messages | A few kilobytes |
| Secret Manager | 6 active secret versions, 10,000 access operations | 3 active versions, 3 accesses per instance start |
| Cloud Build | 2,500 build-minutes | About 1 minute per deployment |
| Artifact Registry | 0.5 GB of storage | About 0.1 GB per image. Delete old images (see Operations) |
| Cloud Logging | 50 GiB of logs | A few lines per request |

Not free, but a fraction of a yen: the source upload of each deployment (a few hundred kilobytes) is stored in a
Cloud Storage bucket in `asia-northeast1`, which is outside the free tier of Cloud Storage.

The LINE Messaging API has its own monthly quota of free messages, shared with the scheduled notification.
Every email is one message.

## Setup

Run the steps in this order, after the pull request with this document was merged.
All commands are run by a person with the Owner role on the project, in the root of a checkout of `main`.

### 0. Check the OAuth client

`users.watch` only accepts a topic in the same Google Cloud project as the OAuth client that calls it.
Open [APIs & Services > Credentials](https://console.cloud.google.com/apis/credentials?project=portfolio-391320)
and check that the OAuth client used for `GOOGLE_OAUTH_TOKEN` is listed in the project `portfolio-391320`.

If the client belongs to another project, stop here. Either the topic or the client has to move, and
`GMAIL_PUSH_TOPIC` in `.github/workflows/renew-gmail-watch.yml` has to follow.

### 1. Variables and APIs

```bash
PROJECT_ID=portfolio-391320
REGION=asia-northeast1
TOPIC=gmail-rinkai-push
SUBSCRIPTION=gmail-rinkai-push-to-run
SERVICE=gmail-rinkai-push
RUN_SA=gmail-rinkai-push-run
PUSH_SA=gmail-rinkai-push-invoker
RUN_SA_EMAIL="${RUN_SA}@${PROJECT_ID}.iam.gserviceaccount.com"
PUSH_SA_EMAIL="${PUSH_SA}@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud config set project "$PROJECT_ID"
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')

gcloud services enable \
  gmail.googleapis.com \
  pubsub.googleapis.com \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com
```

The topic name is also written in `.github/workflows/renew-gmail-watch.yml` (`GMAIL_PUSH_TOPIC`).
Change both when you change `TOPIC`.

### 2. Pub/Sub topic

Gmail publishes as `gmail-api-push@system.gserviceaccount.com`, so this account needs the right to publish.

```bash
gcloud pubsub topics create "$TOPIC"

gcloud pubsub topics add-iam-policy-binding "$TOPIC" \
  --member=serviceAccount:gmail-api-push@system.gserviceaccount.com \
  --role=roles/pubsub.publisher
```

### 3. Service accounts

One account runs the Cloud Run service and reads the secrets. The other one is only used by Pub/Sub to call the service.

```bash
gcloud iam service-accounts create "$RUN_SA" --display-name='Gmail push receiver (Cloud Run)'
gcloud iam service-accounts create "$PUSH_SA" --display-name='Gmail push receiver (Pub/Sub invoker)'
```

### 4. Secret Manager

The values are the same as the GitHub Secrets `GOOGLE_OAUTH_TOKEN`, `LINE_CHANNEL_ACCESS_TOKEN` and `LINE_USER_ID`.
GitHub does not show a secret again, so take them from where they were created.
The commands below neither print the values nor leave them in the shell history.

```bash
for SECRET in notifications-google-oauth-token notifications-line-channel-access-token notifications-line-user-id; do
  gcloud secrets create "$SECRET" --replication-policy=automatic
  gcloud secrets add-iam-policy-binding "$SECRET" \
    --member="serviceAccount:${RUN_SA_EMAIL}" \
    --role=roles/secretmanager.secretAccessor
done

# Google: token.pickle from scripts/setup_oauth.py, encoded the same way as the GitHub Secret (on Linux: base64 token.pickle)
base64 -i token.pickle | tr -d '\n' | gcloud secrets versions add notifications-google-oauth-token --data-file=-

# LINE: paste the value and press Enter. Nothing is shown while typing
read -rs VALUE && printf '%s' "$VALUE" | gcloud secrets versions add notifications-line-channel-access-token --data-file=-
read -rs VALUE && printf '%s' "$VALUE" | gcloud secrets versions add notifications-line-user-id --data-file=-
unset VALUE
```

If `token.pickle` is gone, create it again with `scripts/setup_oauth.py` (see the README) and update the GitHub Secret as well.

### 5. Deploy to Cloud Run

`gcloud run deploy --source .` uploads the directory, builds the `Dockerfile` with Cloud Build and deploys the image.
`.gcloudignore` limits the upload to the files the image needs. Check the list before the first deployment:
it must contain only `Dockerfile`, `.dockerignore`, `pyproject.toml`, `uv.lock` and files under `src/`.

```bash
gcloud meta list-files-for-upload

gcloud run deploy "$SERVICE" \
  --source . \
  --region "$REGION" \
  --no-allow-unauthenticated \
  --invoker-iam-check \
  --service-account "$RUN_SA_EMAIL" \
  --set-secrets 'GOOGLE_OAUTH_TOKEN=notifications-google-oauth-token:latest,LINE_CHANNEL_ACCESS_TOKEN=notifications-line-channel-access-token:latest,LINE_USER_ID=notifications-line-user-id:latest' \
  --concurrency 1 \
  --max-instances 1 \
  --min-instances 0 \
  --cpu 1 \
  --memory 512Mi \
  --timeout 60
```

- `--no-allow-unauthenticated` and `--invoker-iam-check` are required: the receiver itself does not check the caller.
  `--invoker-iam-check` turns the IAM check back on if it was disabled on an existing service.
- `--concurrency 1` and `--max-instances 1` are required: two pushes handled at the same time could send the same email twice.
  They make this unlikely, not impossible (see "How it works").
- On the first deployment gcloud asks whether to create the Artifact Registry repository `cloud-run-source-deploy`. Answer yes.
- If the build fails with a permission error, the build service account lacks `roles/run.builder`.
  See [Deploy services from source code](https://cloud.google.com/run/docs/deploying-source-code).

After every deployment, check that a call without a token is rejected before it reaches the receiver:

```bash
SERVICE_URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')

# Must print 403 (or 401). 500 or 204 means that the call reached the receiver: stop and fix the deployment
curl -s -o /dev/null -w '%{http_code}\n' -X POST "${SERVICE_URL}/"

# Must print nothing or false. true means that the IAM check is disabled
gcloud run services describe "$SERVICE" --region "$REGION" --format export | grep invoker-iam-disabled

# Must show no line of the receiver for this call (no "unread=..." and no "Error handling push")
gcloud run services logs read "$SERVICE" --region "$REGION" --limit 20
```

### 6. Let Pub/Sub call the service

```bash
gcloud run services add-iam-policy-binding "$SERVICE" \
  --region "$REGION" \
  --member="serviceAccount:${PUSH_SA_EMAIL}" \
  --role=roles/run.invoker

# Pub/Sub creates the OIDC token of the push service account
gcloud iam service-accounts add-iam-policy-binding "$PUSH_SA_EMAIL" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-pubsub.iam.gserviceaccount.com" \
  --role=roles/iam.serviceAccountTokenCreator
```

### 7. Push subscription

```bash
SERVICE_URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')

gcloud pubsub subscriptions create "$SUBSCRIPTION" \
  --topic "$TOPIC" \
  --push-endpoint "${SERVICE_URL}/" \
  --push-auth-service-account "$PUSH_SA_EMAIL" \
  --push-auth-token-audience "$SERVICE_URL" \
  --ack-deadline 60 \
  --min-retry-delay 10s \
  --max-retry-delay 600s \
  --message-retention-duration 1d \
  --expiration-period never
```

- `--expiration-period never`: by default a subscription is deleted after 31 days without a successful push.
- `--message-retention-duration 1d`: a push that keeps failing is retried for one day, with a delay growing from 10 seconds to 10 minutes.
  After that the email is still unread, and the next push sends it.

### 8. Start the watch

Run the workflow once by hand. From then on it runs every day at 3:23 JST.

```bash
gh workflow run renew-gmail-watch.yml -R tqer39/notifications
```

Check both of these:

- The step "Renew Gmail watch" prints `Gmail watch renewed. It expires at ...` (about 7 days later).
- Gmail sends one notification right after the call, so the Cloud Run log shows a request with `unread=0 sent=0 failed=0`:

  ```bash
  gcloud run services logs read "$SERVICE" --region "$REGION" --limit 20
  ```

Unread emails that already have the label are all sent to LINE by this first push.

### 9. Try it

In Gmail, add the label `Family/臨海セミナー入退室連絡` to any unread email.
The LINE message should arrive within a few seconds, and the email becomes read.

## Operations

| Situation | What to do |
| --- | --- |
| A change to `src/`, `Dockerfile`, `pyproject.toml` or `uv.lock` was merged | Deploy again with the command of step 5. Nothing is deployed automatically. An email that arrives during the deployment may be sent twice |
| `GOOGLE_OAUTH_TOKEN` or a LINE value was replaced | Update the GitHub Secret, add a new version with the command of step 4, deploy again (the value is read when an instance starts), then disable the old version |
| Discord says that `Renew Gmail Watch` failed | Open the run. The error names the stage that failed (`config`, `gmail_auth`, `label_lookup` or `watch_call`) and the type of the exception. After fixing the cause, run the workflow by hand. There are 7 days from the last successful renewal |
| No LINE message arrives | Check the Cloud Run log (step 8), then the last run of `Renew Gmail Watch`, then whether the email is unread and has the label |
| Old images use storage | Delete old images of `cloud-run-source-deploy` in [Artifact Registry](https://console.cloud.google.com/artifacts?project=portfolio-391320) |
| Stop the notification | Disable the workflow `Renew Gmail Watch` and delete the subscription. The watch ends by itself within 7 days |

Deployment is manual on purpose. A deployment from GitHub Actions needs a Workload Identity pool, a provider and a
deploy service account that may change Cloud Run and act as its service account.
For a service that changes a few times a year, that is more to set up and to protect than the manual command.
