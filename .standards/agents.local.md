# notifications

人向けの説明は `README.md` と `TESTING.md` にある。ここには、そこにないエージェント向けの決まりだけを書く。

## コード

- `src/` の関数に Google 形式の docstring を付ける。
- テストで Gmail、LINE、Discord、GitHub の実際の API を呼ばない。

## Git

- コミットメッセージは英語で、Conventional Commits 形式で書く。
- PR は、CI の成功とレビューの承認の後にマージする。

## 開発日誌

- 大きな変更は、当日の `docs/dev-diary/YYYY-MM-DD.md` に書く。構成は既存の日誌に合わせる。
- セッションの終了時と、依頼されたときに書く。
- 前回の日誌より後の、まだ書いていない作業をすべて書く。未コミットの変更も、コミット済みの作業も含む。
