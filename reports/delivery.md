# 3.0.0の公開・取得確認

確認日：2026-12-09（Asia/Tokyo）。

## 公開先

- リポジトリ：https://github.com/hallelujah097hallelujah-design/ai-office
- 内容の固定コミット：`043aa8aab8d65fd87f2e7b4e94862abe2b8bdaf6`
- 配布を有効化したコミット：`a7bfbb39c7fc0c0a90caae3fa0fc442937187e5f`
- ZIP：[ai-office-v3.0.0-students.zip](https://raw.githubusercontent.com/hallelujah097hallelujah-design/ai-office/a7bfbb39c7fc0c0a90caae3fa0fc442937187e5f/dist/ai-office-v3.0.0-students.zip)

## 実際に確認した結果

1. GitHubの再取得したtreeで、公開した90テキストファイルのblob hashが検証済みローカル内容と一致した。manifestとZIPを加えた公開時点のblobは92件。
2. GitHubからZIPを再取得し、7,312バイトの元ZIPと完全一致を確認した。ZIP SHA-256は `1e8b47d53a52be825e5d1775ef5df711920bc7cf95a4b782a61529fc6f602b28`。
3. 公開先のmainのmanifestが3.0.0と上記内容コミットを指定していることを確認した。
4. 配布用の実際のPythonローダーを、ローカル取得モードを使わずに実行した。`transport=github-https`、`file_count=76`で完了し、全ファイルのSHA-256とサイズ照合に成功した。
5. GitHub上の[初回Actions実行](https://github.com/hallelujah097hallelujah-design/ai-office/actions/runs/48227138968)は`success`。全unittestと自動配布処理のステップが成功した。初版は既に内容一致しているため、追加版を生成せずmainは有効化コミットのままだった。
6. ローカル24テスト、正式なスキル形式検査、保存後のスキルと配布用ロジックの一致も確認した。詳細は[検証記録](validation.md)。

この記録は配布・取得の完了証拠であり、生徒の実サイト運転の完了証拠ではない。本人用のオフィス画面、接続、初回案件、スケジュールは、スキル起動後に各本人の環境で作成・確認する。
