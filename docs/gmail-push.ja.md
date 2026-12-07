# Gmail のプッシュ通知（臨海セミナーの入退室連絡）

[🇺🇸 English](gmail-push.md)

Gmail のラベル `Family/臨海セミナー入退室連絡` が付いたメールを、届いたらすぐ LINE に通知します。
定期実行のワークフロー（`gmail-to-line-notification.yml`）とは別の仕組みで、定期実行はそのまま動き続けます。

## 仕組み

```text
Gmail（users.watch、このラベルだけ）
  → Pub/Sub トピック
  → push サブスクリプション（専用のサービスアカウントの OIDC トークン）
  → Cloud Run（src/gmail_push_receiver.py、未認証の呼び出しは不可）
  → LINE
```

- push の中身は使いません。push が来るたびに、受け口がラベル付きの未読メールを探します。
  見つけたメールを古い順にすべて LINE へ送り、送れたものから既読にします。
  データベースは要りません。同じ push が繰り返されても、同じメールを 2 回送りません。
- 共有しているのは未読かどうかだけなので、まれな 2 つの場合には、同じメールが 2 回届くことがあります。
  - LINE には送れたが、Gmail で既読にできなかった場合。エラーをログに出し、次の push で同じメールをもう 1 回送ります。
  - 2 つのインスタンスが同時に push を処理した場合。Cloud Run は一時的に `--max-instances` より多く動くことがあり、
    デプロイ中は古いリビジョンと新しいリビジョンが両方動くことがあります。
- LINE に送れなかったメールは未読のまま残り、受け口は 500 を返します。Pub/Sub が push を送り直します。
- LINE の文面は定期実行の通知と同じ形です。件名、差出人、本文の先頭 500 文字を送ります。
  プレーンテキストの本文がないメールでは、Gmail が作る要約（`snippet`）を本文として送ります。
- LINE の送り先は、定期実行の通知と同じチャンネルとユーザーです。
- ログには、メッセージ ID、失敗した段階、例外の型だけを出します。件名、本文、例外の本文は出しません。
  OAuth のエラーの本文には、リフレッシュトークンが入ることがあるためです。
- watch は 7 日で切れます。ワークフロー `Renew Gmail Watch`（`renew-gmail-watch.yml`）が、1 日 1 回 `users.watch` を呼び直します。
  定期実行の更新が失敗すると、そのたびに `DISCORD_WEBHOOK_URL` の Discord へ通知します。
- Gmail は、`users.watch` が成功するたびに、通知を 1 件送ります。
  このため受け口は、毎日の更新の直後にも 1 回動き、通知が欠けたメールを拾います。

## 遅れと費用の目安

**遅れ**: Gmail に届いてから LINE に通知されるまで、ふつうは数秒から 15 秒ほどです。
Google は、Pub/Sub がふつうは数秒以内に通知を届けるとしています。
Cloud Run は使わない間は 0 台になるので、起動に数秒かかることがあります。
Google は、まれに通知が遅れたり欠けたりするともしています。
欠けた通知は次の push で補われます。遅くとも、毎日の watch の更新のときに補われます。

**費用**: 無料枠に収まる見込みで、月 0 円です。数値は 2026 年 12 月時点の月ごとの無料枠です。
変更は[無料枠のページ](https://cloud.google.com/free/docs/free-cloud-features)で確かめてください。

| サービス | 無料枠 | 見込みの使用量 |
| --- | --- | --- |
| Cloud Run（リクエストベースの課金） | 200 万リクエスト、180,000 vCPU 秒、360,000 GB 秒 | 数秒のリクエストが数百回 |
| Pub/Sub | メッセージ 10 GiB | 数キロバイト |
| Secret Manager | 有効なバージョン 6 個、アクセス 10,000 回 | 有効なバージョン 3 個、起動のたびに 3 回 |
| Cloud Build | ビルド 2,500 分 | デプロイ 1 回につき約 1 分 |
| Artifact Registry | ストレージ 0.5 GB | イメージ 1 個で約 0.1 GB。古いイメージは消す（「運用」を参照） |
| Cloud Logging | ログ 50 GiB | リクエスト 1 回につき数行 |

無料ではないものが 1 つあります。デプロイのたびにアップロードするソース（数百キロバイト）は、
`asia-northeast1` の Cloud Storage のバケットに置かれ、Cloud Storage の無料枠の対象外です。費用は 1 円未満です。

LINE Messaging API には、無料で送れる月ごとの通数の上限があり、定期実行の通知と共用です。
メール 1 通が 1 通のメッセージになります。

## セットアップ

この文書を含む PR をマージした後に、上から順に実行します。
コマンドはすべて、プロジェクトのオーナー権限を持つ人が、`main` をチェックアウトしたディレクトリのルートで実行します。

### 0. OAuth クライアントを確かめる

`users.watch` は、呼び出した OAuth クライアントと同じ Google Cloud プロジェクトのトピックしか受け付けません。
[API とサービス > 認証情報](https://console.cloud.google.com/apis/credentials?project=portfolio-391320)を開き、
`GOOGLE_OAUTH_TOKEN` に使った OAuth クライアントが、プロジェクト `portfolio-391320` にあることを確かめます。

別のプロジェクトのクライアントだった場合は、ここで止めます。トピックかクライアントのどちらかを移し、
`.github/workflows/renew-gmail-watch.yml` の `GMAIL_PUSH_TOPIC` も合わせる必要があります。

### 1. 変数と API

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

トピックの名前は `.github/workflows/renew-gmail-watch.yml` の `GMAIL_PUSH_TOPIC` にも書いてあります。
`TOPIC` を変えるときは、両方を変えます。

### 2. Pub/Sub トピック

Gmail は `gmail-api-push@system.gserviceaccount.com` として発行するので、このアカウントに発行の権限を与えます。

```bash
gcloud pubsub topics create "$TOPIC"

gcloud pubsub topics add-iam-policy-binding "$TOPIC" \
  --member=serviceAccount:gmail-api-push@system.gserviceaccount.com \
  --role=roles/pubsub.publisher
```

### 3. サービスアカウント

1 つは Cloud Run のサービスを動かし、秘密の値を読みます。もう 1 つは、Pub/Sub がサービスを呼ぶためだけに使います。

```bash
gcloud iam service-accounts create "$RUN_SA" --display-name='Gmail push receiver (Cloud Run)'
gcloud iam service-accounts create "$PUSH_SA" --display-name='Gmail push receiver (Pub/Sub invoker)'
```

### 4. Secret Manager

値は、GitHub の Secrets の `GOOGLE_OAUTH_TOKEN`、`LINE_CHANNEL_ACCESS_TOKEN`、`LINE_USER_ID` と同じものです。
GitHub は登録済みの Secret を表示しないので、値は発行元から取ります。
次のコマンドは、値を画面に出さず、シェルの履歴にも残しません。

```bash
for SECRET in notifications-google-oauth-token notifications-line-channel-access-token notifications-line-user-id; do
  gcloud secrets create "$SECRET" --replication-policy=automatic
  gcloud secrets add-iam-policy-binding "$SECRET" \
    --member="serviceAccount:${RUN_SA_EMAIL}" \
    --role=roles/secretmanager.secretAccessor
done

# Google: scripts/setup_oauth.py が作った token.pickle を、GitHub の Secret と同じ形に変換する（Linux では base64 token.pickle）
base64 -i token.pickle | tr -d '\n' | gcloud secrets versions add notifications-google-oauth-token --data-file=-

# LINE: 値を貼り付けて Enter を押す。入力中は何も表示されない
read -rs VALUE && printf '%s' "$VALUE" | gcloud secrets versions add notifications-line-channel-access-token --data-file=-
read -rs VALUE && printf '%s' "$VALUE" | gcloud secrets versions add notifications-line-user-id --data-file=-
unset VALUE
```

`token.pickle` が残っていない場合は、`scripts/setup_oauth.py` で作り直し（README を参照）、GitHub の Secret も更新します。

### 5. Cloud Run へのデプロイ

`gcloud run deploy --source .` は、ディレクトリをアップロードし、Cloud Build で `Dockerfile` をビルドして、イメージをデプロイします。
`.gcloudignore` が、アップロードするファイルをイメージに必要なものだけに絞ります。最初のデプロイの前に一覧を確かめます。
一覧にあってよいのは、`Dockerfile`、`.dockerignore`、`pyproject.toml`、`uv.lock`、`src/` の下のファイルだけです。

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

- `--no-allow-unauthenticated` と `--invoker-iam-check` は必須です。受け口のコードは、呼び出し元を確かめません。
  `--invoker-iam-check` は、既存のサービスで IAM のチェックが無効にされていた場合に、有効に戻します。
- `--concurrency 1` と `--max-instances 1` は必須です。2 つの push を同時に処理すると、同じメールを 2 回送ることがあります。
  これで同時の処理はほぼ起きなくなりますが、なくなるわけではありません（「仕組み」を参照）。
- 最初のデプロイでは、Artifact Registry のリポジトリ `cloud-run-source-deploy` を作るかを gcloud が尋ねます。yes と答えます。
- ビルドが権限のエラーで失敗する場合は、ビルド用のサービスアカウントに `roles/run.builder` がありません。
  [ソースコードからのデプロイ](https://cloud.google.com/run/docs/deploying-source-code)を参照してください。

デプロイのたびに、トークンなしの呼び出しが、受け口に届く前に拒否されることを確かめます。

```bash
SERVICE_URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')

# 403（または 401）が出ること。500 や 204 は、呼び出しが受け口に届いている。そこで止めて、デプロイを直す
curl -s -o /dev/null -w '%{http_code}\n' -X POST "${SERVICE_URL}/"

# 何も出ないか、false が出ること。true は、IAM のチェックが無効になっている
gcloud run services describe "$SERVICE" --region "$REGION" --format export | grep invoker-iam-disabled

# この呼び出しについて、受け口の行（"unread=..." や "Error handling push"）が出ていないこと
gcloud run services logs read "$SERVICE" --region "$REGION" --limit 20
```

### 6. Pub/Sub がサービスを呼べるようにする

```bash
gcloud run services add-iam-policy-binding "$SERVICE" \
  --region "$REGION" \
  --member="serviceAccount:${PUSH_SA_EMAIL}" \
  --role=roles/run.invoker

# Pub/Sub が、push 用のサービスアカウントの OIDC トークンを作る
gcloud iam service-accounts add-iam-policy-binding "$PUSH_SA_EMAIL" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-pubsub.iam.gserviceaccount.com" \
  --role=roles/iam.serviceAccountTokenCreator
```

### 7. push サブスクリプション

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

- `--expiration-period never`: 既定では、成功した push が 31 日間ないサブスクリプションは削除されます。
- `--message-retention-duration 1d`: 失敗し続ける push は、10 秒から 10 分まで間隔を広げながら、1 日のあいだ再送されます。
  その後もメールは未読のまま残り、次の push で送られます。

### 8. watch を始める

ワークフローを 1 回、手動で実行します。以後は毎日 3:23（日本時間）に動きます。

```bash
gh workflow run renew-gmail-watch.yml -R tqer39/notifications
```

次の 2 つを確かめます。

- ステップ「Renew Gmail watch」が `Gmail watch renewed. It expires at ...`（約 7 日後）を出力している。
- Gmail が呼び出しの直後に通知を 1 件送るので、Cloud Run のログに `unread=0 sent=0 failed=0` のリクエストが出ている。

  ```bash
  gcloud run services logs read "$SERVICE" --region "$REGION" --limit 20
  ```

すでにラベルが付いている未読メールがあると、この最初の push ですべて LINE に送られます。

### 9. 試す

Gmail で、未読のメールのどれかにラベル `Family/臨海セミナー入退室連絡` を付けます。
数秒で LINE に通知が届き、メールが既読になります。

## 運用

| 場面 | すること |
| --- | --- |
| `src/`、`Dockerfile`、`pyproject.toml`、`uv.lock` の変更をマージした | 手順 5 のコマンドでデプロイし直す。自動ではデプロイされない。デプロイ中に届いたメールは、2 回送られることがある |
| `GOOGLE_OAUTH_TOKEN` か LINE の値を作り直した | GitHub の Secret を更新し、手順 4 のコマンドで新しいバージョンを足し、デプロイし直す（値は起動のときに読まれる）。その後、古いバージョンを無効にする |
| Discord に `Renew Gmail Watch` の失敗が届いた | 実行を開く。エラーには、失敗した段階（`config`、`gmail_auth`、`label_lookup`、`watch_call`）と例外の型が出る。原因を直した後、ワークフローを手動で実行する。猶予は、最後に成功した更新から 7 日 |
| LINE に通知が届かない | Cloud Run のログ（手順 8）、`Renew Gmail Watch` の最後の実行、メールが未読でラベルが付いているか、の順に確かめる |
| 古いイメージがストレージを使う | [Artifact Registry](https://console.cloud.google.com/artifacts?project=portfolio-391320) で `cloud-run-source-deploy` の古いイメージを消す |
| 通知をやめる | ワークフロー `Renew Gmail Watch` を無効にし、サブスクリプションを削除する。watch は 7 日以内に切れる |

デプロイは、あえて手動にしています。GitHub Actions からデプロイするには、Workload Identity のプールとプロバイダー、
それに Cloud Run を変更でき、Cloud Run のサービスアカウントとして動けるデプロイ用のサービスアカウントが要ります。
年に数回しか変わらないサービスでは、用意するものと守るものが、手動のコマンドより多くなります。
