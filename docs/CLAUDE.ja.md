# CLAUDE.md

このファイルは、このリポジトリでコードを扱う際にClaude Code (claude.ai/code) に対するガイダンスを提供します。

## プロジェクト概要

Gmail to LINE通知システム - Gmail API を使って「Family/お荷物滞留お知らせメール」ラベルの付いた未読メールを監視し、新しいメールが見つかったらLINE Messaging APIに通知を送信するGitHub Actionsワークフローです。

## 現在の技術スタック

- **言語**: Python 3.13
- **パッケージマネージャー**: uv
- **フレームワーク**: なし（スタンドアロンスクリプト）
- **テスト**: pytest with coverage
- **リンター**: ruff (code style & formatting)
- **型チェック**: mypy
- **CI/CD**: GitHub Actions
- **デプロイ**: GitHub Actions scheduled workflow

## プロジェクト構造

```
notifications/
├── .github/workflows/       # GitHub Actions ワークフロー
│   ├── gmail-to-line-notification.yml  # メイン通知ワークフロー
│   └── test.yml                        # PRテストワークフロー
├── src/                     # ソースコード
│   ├── __init__.py
│   ├── gmail_notifier.py    # Gmail + LINE 通知ロジック
│   └── discord_failure_notifier.py  # Discord への失敗・復旧通知
├── tests/                   # テストコード
│   ├── __init__.py
│   ├── conftest.py
│   ├── test_gmail_notifier.py
│   └── test_discord_failure_notifier.py
├── scripts/                 # 開発用スクリプト
│   ├── test_local.py        # ローカル統合テスト
│   └── run_tests.sh         # テストランナー
├── docs/                    # ドキュメント
│   ├── README.ja.md
│   ├── TESTING.ja.md
│   └── CLAUDE.ja.md
├── Makefile                 # 開発タスク
├── pyproject.toml          # Python プロジェクト設定
├── .env.example            # 環境変数テンプレート
└── README.md               # プロジェクト概要
```

## 開発コマンド

### 基本的なコマンド

```bash
# 初回セットアップ
make setup

# 全テスト実行
make all-tests

# 単体テスト実行
make test

# 静的解析
make lint

# コードフォーマット
make format

# ローカル統合テスト
make local-test

# ヘルプを表示
make help
```

### 直接実行

```bash
# 依存関係インストール
uv sync --frozen

# テスト実行
uv run pytest -v --cov=src

# リンター実行
uv run ruff check .
uv run ruff format --check .
uv run mypy .

# ローカルテスト
uv run python scripts/test_local.py
```

## API設定

このプロジェクトは以下のAPIを使用します：

### 必要な GitHub Secrets

| Secret名 | 説明 | 取得方法 |
|----------|------|----------|
| `GOOGLE_OAUTH_TOKEN` | refresh_token付きOAuth 2.0認証情報（base64エンコードpickle） | ローカルOAuthフローで生成 |
| `LINE_CHANNEL_ACCESS_TOKEN` | LINE Messaging API チャンネルトークン | LINE Developers Console |
| `LINE_CHANNEL_ACCESS_TOKEN_SANDBOX` | LINE Messaging API サンドボックスチャンネルトークン | LINE Developers Console |
| `LINE_USER_ID` | 通知送信先のLINEユーザーID | LINE Official Account Manager |
| `LINE_USER_ID_SANDBOX` | サンドボックス通知送信先のLINEユーザーID | LINE Official Account Manager |
| `DISCORD_WEBHOOK_URL` | Discord の Webhook URL（失敗・復旧の通知用） | Discord のチャンネル設定（連携サービス → ウェブフック） |

### Gmail API設定

**OAuth 2.0認証（現在の実装）:**

1. Google Cloud ConsoleでOAuth 2.0クライアント認証情報を作成
2. Gmail APIを有効化
3. `scripts/test_local.py`を使用してローカルでOAuthトークンを生成
4. 生成された`token.pickle`ファイルをbase64エンコード
5. エンコードしたトークンを`GOOGLE_OAUTH_TOKEN`としてGitHub Secretsに設定

**重要な注意事項:**

- OAuthトークンには期限切れ時の自動更新用refresh_tokenが含まれる
- refresh_tokenを取得するには`access_type='offline'`が必要
- GitHub Actionsでは期限切れトークンをrefresh_tokenを使って自動更新する

### LINE Messaging API設定

1. LINE Developers Consoleでチャンネル作成
2. Messaging API有効化
3. チャンネルアクセストークン取得
4. ユーザーIDを取得

## コーディング規約

### Python コーディングスタイル

- **インデント**: ハードタブ使用
- **文字列**: シングルクォート使用
- **行長**: 120文字以下
- **型注釈**: 必須（mypyでチェック）

### ファイル構成規約

- すべてのPythonファイルにタイプヒント必須
- docstring必須（Google style）
- テストファイルは対応するソースファイルと同じ構造

### Git コミット規約

- コミットメッセージは英語
- Conventional Commits形式を推奨
- 1コミット1機能

## テスト戦略

### ユニットテスト

- pytest使用
- カバレッジ85%以上
- モックを使用してAPI呼び出しを模擬

### 統合テスト

- `scripts/test_local.py`で完全なワークフローテスト
- 実際のAPIは呼び出さずモックで動作確認

### 静的解析

- ruff: コードスタイル、フォーマット
- mypy: 型チェック（strict設定）

## デプロイメント

### 自動デプロイ

- GitHub Actionsで日本時間 7:00, 12:00, 17:00 に自動実行（1日3回）
- 手動トリガーも可能

### 環境

- **本番**: GitHub Actions上でワークフロー実行
- **テスト**: ローカル環境でモックテスト

## トラブルシューティング

### よくある問題

1. **Gmail API認証エラー**
   - `GOOGLE_OAUTH_TOKEN`が期限切れかつrefresh_tokenが不足していないか確認
   - リフレッシュに失敗した場合は`access_type='offline'`でOAuthトークンを再生成
   - OAuth クライアント認証情報の設定を確認

2. **LINE通知が届かない**
   - チャンネルアクセストークン確認
   - ユーザーID確認

3. **テストが失敗する**
   - `.env.test`ファイル存在確認
   - モックデータ設定確認

### ログ確認

- GitHub Actions: Actionsタブでワークフロー実行ログ確認
- ローカル: `uv run python scripts/test_local.py`でデバッグ

## pre-commitフック

このプロジェクトではpre-commitを使用してコード品質を維持しています。

### セットアップ

```bash
# pre-commitをインストール
pip install pre-commit

# gitフックをインストール
pre-commit install
```

### 手動実行

```bash
# すべてのファイルに対してフックを実行
pre-commit run --all-files

# 特定のフックのみ実行
pre-commit run <hook-id>
```

### 設定されているフック

- **check-added-large-files**: 512KB以上のファイルの追加を防止
- **check-json**: JSONファイルの構文チェック
- **check-yaml**: YAMLファイルの構文チェック
- **detect-aws-credentials**: AWSクレデンシャルの検出
- **detect-private-key**: 秘密鍵の検出（テストファイル除く）
- **end-of-file-fixer**: ファイル末尾の改行を修正
- **mixed-line-ending**: 改行コードをLFに統一
- **trailing-whitespace**: 行末の空白を削除
- **yamllint**: YAMLファイルのリント
- **cspell**: スペルチェック
- **markdownlint-cli2**: Markdownファイルのリント
- **textlint**: 日本語テキストのリント
- **shellcheck**: シェルスクリプトのリント
- **prettier**: YAML/JSONファイルのフォーマット
- **actionlint**: GitHub Actionsワークフローのリント
- **ruff**: Pythonコードのリント・フォーマット
- **mypy**: Python型チェック

## 新機能追加時の手順

1. **ブランチ作成**: `git checkout -b feature/新機能名`
2. **実装**: コーディング規約に従って実装
3. **テスト追加**: ユニットテスト、統合テストを追加
4. **ローカルテスト**: `make all-tests`で全テスト実行
5. **コミット**: 規約に従ってコミット
6. **プルリクエスト**: GitHub でPR作成
7. **CI確認**: GitHub ActionsでCI/CDが成功することを確認

## セキュリティ考慮事項

- 認証情報は絶対にコードにハードコーディングしない
- GitHub Secretsを使用
- テスト時は必ずモックを使用
- 定期的にアクセストークンを更新

## アーキテクチャノート

### 設定システム

アプリケーションは中央集権的な設定システム（`src/config.py`）を使用し、以下の機能を提供：

- 環境変数の自動読み込み
- 別々のLINEチャンネルを使用したテスト用サンドボックスモードのサポート
- Google、LINE API用の型安全な設定クラスを提供
- 環境変数選択による本番環境とサンドボックス環境の両方の処理

### Gmail統合

- 自動トークンリフレッシュ機能付きのOAuth 2.0認証を使用
- 「Family/お荷物滞留お知らせメール」ラベルの付いたメールを検索
- 未読メールのみを処理
- 処理後にメールを既読にマーク
- refresh_tokenメカニズムによりトークン期限切れを適切に処理

### LINE統合

- フォーマットされた通知を送信
- メール件名、送信者、本文を含む
- 配信失敗時のエラーハンドリング

### Discord統合

- `src/discord_failure_notifier.py` を、定期実行のたびに `notify-failure` ジョブで動かす。キャンセルやタイムアウトの後にも動く（`workflow_dispatch` は対象外）
- 成功以外の結果（`cancelled` を含む）を、過去の実行でも今回の実行でも失敗として扱う
- 再実行は同じ実行の 1 つ前の attempt と比べ、古い実行の再実行は判定しない
- 通知するのは、2 回連続で失敗したとき、その後 21 回失敗が続くごと、復旧したときの 1 回だけ
- 連続失敗の回数は GitHub API（`actions: read`）で数えるので、状態を保存しない
- 標準ライブラリだけで動くので、依存のインストールに失敗しても通知できる
- ステップを失敗させず、Webhook URL をログに出さない

### エラーハンドリング

- 包括的なtry-catchブロック
- 詳細なエラーログ
- 失敗が続いたときと復旧したときの Discord 通知
- デバッグ用のGitHub Actions出力

## 参考資料

- [Gmail API Documentation](https://developers.google.com/gmail/api)
- [LINE Messaging API Documentation](https://developers.line.biz/en/reference/messaging-api/)
- [Discord Webhook Documentation](https://discord.com/developers/docs/resources/webhook)
- [GitHub Actions Documentation](https://docs.github.com/en/actions)

## 開発日誌

コードベースに重要な変更を加える際は、`docs/dev-diary/YYYY-MM-DD.md` 形式で開発日誌を記録してください。

### 目的

- 主要な変更とその理由を記録
- 技術的な決定と実装の詳細を文書化
- 遭遇した問題とその解決策を追跡
- 将来の開発者のためのコンテキストを提供

### 作成ルール

開発日誌は以下のルールに従って作成する：

1. **作成タイミング**: コミットされていない変更や、前回の日誌以降の文書化されていない作業がある場合に作成
2. **ファイル命名**: `docs/dev-diary/YYYY-MM-DD.md` 形式で今日の日付を使用
3. **自動作成**: 今日の日付のファイルが存在しない場合は自動的に作成
4. **対象期間**: 最後の日誌エントリ以降のすべての開発作業を文書化（コミット日時に関係なく）
5. **タイミング**: 開発セッションの終了時または要求された時に作成

### 形式

各日誌エントリには以下を含める：

- **概要**: 作業の簡潔な要約
- **実装詳細**: 行った技術的変更
- **テスト結果**: 変更の検証
- **問題と解決策**: 遭遇した問題とその解決方法
- **今後の検討事項**: 次のステップや必要な改善
- **気分**: 作業中の開発者の感情、学び、振り返り
- **リファクタリングできそうな余地**: 改善や再構築が可能なコード領域

### 例

OAuth 2.0認証移行の例については `docs/dev-diary/2025-07-03.md` を参照してください。
