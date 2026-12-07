# notifications

通知サービスを管理するためのリポジトリです。

## 機能

- Gmail to LINE 通知ワークフロー
  - Gmail で "Family/お荷物滞留お知らせメール" ラベルが付いた未読メールを監視
  - 新しいメールが見つかったら LINE に通知を送信
  - 処理済みのメールを既読にマーク
  - 定期実行の失敗が続いたときと、復旧したときに Discord へ通知を送信
- Gmail のプッシュ通知
  - "Family/臨海セミナー入退室連絡" ラベルが付いたメールを、届いてから数秒で LINE に通知
  - Gmail のプッシュ通知と Cloud Run で動く（「Gmail のプッシュ通知」を参照）

## セットアップ

### 必要な GitHub Secrets

1. **GOOGLE_OAUTH_TOKEN**
   - Google OAuth 2.0 認証トークン（base64エンコード形式）
   - 必要な権限: Gmail API の読み取りと変更アクセス（gmail.modify スコープ）
   - Google Cloud Console で Gmail API を有効化

2. **LINE_CHANNEL_ACCESS_TOKEN**
   - LINE Messaging API チャンネルアクセストークン
   - LINE Developers Console から作成

3. **LINE_USER_ID**
   - 通知送信先の LINE ユーザー ID
   - LINE Developers Console から取得可能

4. **DISCORD_WEBHOOK_URL**
   - 失敗と復旧を通知する Discord の Webhook URL
   - 作り方は「Discord の失敗通知の設定」を参照

5. **LINE_CHANNEL_ACCESS_TOKEN_SANDBOX** と **LINE_USER_ID_SANDBOX**
   - サンドボックスモードで使う LINE チャンネルのトークンと通知先のユーザー ID
   - サンドボックスモードでは、サンドボックス用のチャンネルへ通知し、件名に `[SANDBOX]` を付ける
   - 手動実行は既定でサンドボックスモードになり、この 2 つがないと失敗する
   - 手動実行で本番のチャンネルへ通知するには、`sandbox` を `false` にする。スケジュール実行は常に本番のチャンネルへ通知する
   - サンドボックスモードでも本番と同じ Gmail を読む。ラベルの付いた未読メールを 1 通選んで既読にし、どのメールにするかは選べない
   - 本物の未読メールがあると、サンドボックスの実行がそれを処理し、本番のチャンネルには通知されない
   - 試す間ずっと、本番のメールが検索に一致しないように隔離する。実行前に確かめるだけでは足りない。確かめてから検索するまでに本物のメールが届くと、それが選ばれる
   - 隔離するには、本番のメールが届かない受信箱（テスト専用の Gmail アカウントなど）を使う。ラベルは `src/config.py` に固定されているため、テスト専用のラベルを使うにはコードの変更が要る
   - 隔離できない共有の本番メールボックスでは試さない
   - 既読にできなくても実行は成功する。実行ログに `marked as read` があるかを確かめる。ない場合は、テスト用のメールを手動で既読にする。未読のままだと、次の本番実行が本番のチャンネルへ通知する

### Discord の失敗通知の設定

1. Discord でサーバーを開き、「サーバー設定」→「連携サービス」→「ウェブフック」を開く（「ウェブフックの管理」権限が必要）
2. 「新しいウェブフック」を押し、名前と通知先のチャンネルを選ぶ
3. 「ウェブフック URL をコピー」を押す
4. GitHub リポジトリの Settings → Secrets and variables → Actions で「New repository secret」を押し、
   Name に `DISCORD_WEBHOOK_URL`、Secret にコピーした URL を入れて保存する

GitHub CLI でも登録できます。URL はプロンプトに貼り付け、シェルの履歴に残さないでください。

```bash
gh secret set DISCORD_WEBHOOK_URL
```

Webhook URL を知っている人は誰でもそのチャンネルに投稿できます。コミットやログに書かないでください。
漏れた場合は Discord で Webhook を削除して作り直し、Secret `DISCORD_WEBHOOK_URL` を新しい URL に更新します。

Secret が空のときは、ワークフローは警告を出すだけで通知を送りません。

通知が届くかを試すには、入力 `discord_test` を `true` にしてワークフローを手動で実行します
（Actions → Gmail to LINE Notification → Run workflow、または
`gh workflow run gmail-to-line-notification.yml -f discord_test=true`）。
この実行は Gmail のチェックも LINE への送信もせず、テストと分かるメッセージを Discord に 1 通だけ送ります。
Secret が空のときと、Discord がメッセージを拒否したときは失敗します。この実行では入力 `sandbox` は無視されます。

### 通知の条件

埋もれないように、通知は次のときだけ送ります。対象は `main` の定期実行です。

| 状況 | 通知 |
|------|------|
| 成功の後の 1 回目の失敗 | なし（一時的な失敗が多いため） |
| 2 回連続の失敗 | 失敗の通知 |
| 失敗が続いている間 | なし。ただし 21 回（約 1 週間）ごとに再通知 |
| 2 回以上連続で失敗した後の成功 | 復旧の通知を 1 回 |

失敗の通知には、連続で失敗した回数、失敗した実行へのリンク、失敗したステップ、エラーの要点が入ります。

成功以外で終わった実行を、過去の実行でも今回の実行でも失敗として扱います。
ジョブのタイムアウトは `cancelled` で終わるので、`cancelled` も失敗に含めます。
通知は別のジョブ（`notify-failure`）で動かすので、キャンセルやタイムアウトで終わった実行の後にも動きます。

再実行は次のように扱います。

- 再実行は、同じ実行の 1 つ前の attempt と比べます。結果が同じなら何も送りません。
  通知済みの失敗を、成功した再実行で直したときは、復旧を通知します。
- 古い実行の再実行（より新しい定期実行がある場合）は通知しません。現在の状態は新しい実行が決めるためです。

例外: GitHub API から実行の履歴を取得できないときは、失敗した実行を毎回（1 回目でも）回数なしで通知します。
黙るほうが害が大きいためです。
手動実行（`workflow_dispatch`。sandbox を含む）は回数に数えず、通知もしません。

### ワークフローの実行

ワークフローは以下のタイミングで実行されます:

- 日本時間 7:00, 12:00, 17:00 に自動実行（1日3回）
- workflow_dispatch による手動実行

### Gmail のプッシュ通知

"Family/臨海セミナー入退室連絡" ラベルが付いたメールは、定期実行を待たずに通知します。
メールが届くと、Gmail が Cloud Pub/Sub のトピックに知らせます（`users.watch`）。
push サブスクリプションが Cloud Run のサービス（`src/gmail_push_receiver.py`）を呼び、
サービスがラベル付きの未読メールをすべて LINE に送って既読にします。定期実行のワークフローには影響しません。

| 項目 | 内容 |
|------|------|
| 届いてから通知までの遅れ | ふつうは数秒から 15 秒ほど。まれに Gmail の通知が遅れたり欠けたりする。欠けた通知は次の push で補われ、遅くとも毎日の watch の更新のときに補われる |
| 費用 | Google Cloud の無料枠に収まる見込み（月 0 円） |
| 重複の防止 | 定期実行と同じ。未読のメールだけを送り、送れたメールを既読にする。まれな例外は手順の文書に記載 |
| LINE への送信の失敗 | メールは未読のまま残り、Pub/Sub が push を送り直す |
| watch の更新 | ワークフロー `Renew Gmail Watch` が 1 日 1 回 `users.watch` を呼ぶ（watch は 7 日で切れる）。定期実行の更新が失敗すると、そのたびに Discord へ通知する |
| Cloud Run の秘密の値 | Secret Manager から渡す。リポジトリにもイメージにも入れない |
| デプロイ | 手動（`gcloud run deploy --source .`） |

Google Cloud 側の用意（API、Pub/Sub、サービスアカウント、Secret Manager、Cloud Run）の手順、費用の目安、
運用は [gmail-push.ja.md](gmail-push.ja.md) にあります。

### Google OAuth の設定

1. **OAuth 2.0 クライアント ID を作成**
   - [Google Cloud Console](https://console.cloud.google.com) にアクセス
   - APIs & Services > Credentials に移動
   - 「認証情報を作成」> 「OAuth 2.0 クライアント ID」を選択
   - アプリケーションの種類を「デスクトップアプリケーション」に設定
   - 認証情報 JSON をダウンロード

2. **Gmail API を有効化**
   - APIs & Services > Library に移動
   - 「Gmail API」を検索
   - API を有効化

3. **OAuth トークンを生成**

   ```bash
   # 依存関係をインストール
   uv sync --frozen

   # セットアップスクリプトを実行
   uv run python scripts/setup_oauth.py <ダウンロードした認証情報JSONのパス>
   ```

   - ブラウザで認証フローに従う
   - Gmail のメッセージの読み取りと変更権限を許可
   - 許可すると、ブラウザが `localhost` に自動でリダイレクトされ、スクリプトが完了する。認可コードの入力は不要
   - 認証情報は `token.pickle` に保存される。トークンは画面に表示されない

4. **トークンの権限を確認**

   ```bash
   # トークンが正しい権限を持っているか確認
   uv run python scripts/check_local_token.py
   ```

   以下のメッセージが表示されれば成功:

   ```
   ✅ Token has gmail.modify scope - can mark emails as read
   ```

5. **GitHub Secrets に追加**

   `token.pickle` を `GOOGLE_OAUTH_TOKEN` として登録する。トークンのコピーと貼り付けは不要:

   ```bash
   # macOS
   base64 -i token.pickle | gh secret set GOOGLE_OAUTH_TOKEN -R tqer39/notifications

   # Linux
   base64 token.pickle | gh secret set GOOGLE_OAUTH_TOKEN -R tqer39/notifications
   ```

   `token.pickle` にはリフレッシュトークンとクライアントシークレットが含まれる。共有やコミットをしないこと。

   **注意**: このトークンはメールの読み取りと既読設定の権限を持ちます。ワークフローが正常に動作するために必要です。

### LINE の設定

1. LINE Messaging API チャンネルを作成
2. チャンネルアクセストークンを取得
3. LINE ユーザー ID を取得

## 開発

### クイックスタート

```bash
# 初回セットアップ
make setup

# 全テストの実行
make all-tests

# 開発モードでの実行
make dev
```

### 共通の開発ルール

このリポジトリは [tqer39/dev-standards](https://github.com/tqer39/dev-standards) を採用しています。
先に [mise](https://mise.jdx.dev/) を導入し、`mise.toml` の内容を確認してから実行します。

```bash
mise trust
mise run bootstrap
mise run check
```

`mise run bootstrap` は、`.standards/lock.json` に記録した版の dev-standards CLI も Git 管理外の
`.standards/cache/` に配置します。`standards:*` のタスクとエージェントの hooks は、この CLI を使います。

`mise.toml` や `.gitignore` などの生成物は `.standards/` の正本から生成します。直接編集しません。

### Git フック

コミットの前に、[lefthook](https://lefthook.dev/) が `lefthook.yml` の検査を実行します。
`make setup` が mise でツールを入れ、フックを登録します。すべてのファイルに対して実行するには、次のコマンドを使います。

```bash
make lefthook
```

### ローカルテスト

詳細なテスト手順については、[TESTING.ja.md](TESTING.ja.md) を参照してください。

### プロジェクト構造

```
notifications/
├── .github/workflows/    # GitHub Actions ワークフロー
├── src/                  # ソースコード
│   ├── gmail_notifier.py
│   ├── discord_failure_notifier.py
│   ├── gmail_push_receiver.py  # Gmail のプッシュ通知の受け口（Cloud Run）
│   ├── gmail_watch.py          # Gmail の watch の更新
│   └── gmail_watch_failure_notifier.py  # watch の更新失敗を Discord へ通知
├── tests/                # テストコード
├── scripts/              # 開発用スクリプト
│   ├── setup_oauth.py    # OAuth トークン生成
│   ├── check_local_token.py # トークン権限確認
│   └── test_local.py     # ローカルテスト
├── docs/                 # ドキュメント
└── Dockerfile            # 受け口の Cloud Run 用イメージ
```

## トラブルシューティング

### よくある問題

| 問題 | 解決方法 |
|------|----------|
| Gmail API 認証エラー | `uv run python scripts/setup_oauth.py` でトークンを再生成 |
| "Request had insufficient authentication scopes" エラー | トークンが readonly スコープです。modify スコープで再生成が必要 |
| LINE 通知が届かない | チャンネルアクセストークンとユーザー ID を確認 |
| Discord の通知が届かない | 「Notify to Discord」ステップの警告を確認。`DISCORD_WEBHOOK_URL` が設定されていて、Webhook が Discord に残っているか確認 |
| メールが見つからない | メールに "Family/お荷物滞留お知らせメール" ラベルがあり、未読であることを確認 |

## ライセンス

ISC License
