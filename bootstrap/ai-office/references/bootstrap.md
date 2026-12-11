# 配布版の取得

ローダー版は3.0.0。入口は https://raw.githubusercontent.com/hallelujah097hallelujah-design/ai-office/main/manifest.json 。GitHub連携では同じリポジトリの `manifest.json` を読む。

起動案内の配布版は3.3.0。ローダーの形式互換性とは別の番号である。まず現在読んでいる `SKILL.md` の親ディレクトリを特定し、同梱の `scripts/fetch_rules.py` を絶対パスで呼び出す。ZIPを添付しただけか、本人のスキルとして正式に登録されたか、現在のDotがこの実体を読めるかを区別する。

1. 入口の `schema_version=1`、リポジトリの完全一致、ローダー互換性、版、40桁の `content_commit`、相対パス、SHA-256を確認する。
2. `content_commit` を固定し、`release_manifest_path` を取得する。内容のSHA-256が入口の指定と一致することを確認する。
3. 版一覧の各パスを同じコミットから取得する。パスの飛び出し・絶対パス・重複・外部ホストを許さない。各ファイルのSHA-256とバイト数を照合する。
4. 完全取得後にその版を使用可能と記録する。途中まで取得したフォルダを完成版にしない。
5. 取得した版に `rules/autonomy.md` があれば最初に読む。続けて `rules/operating-model.md` と、その工程の参照順で読む。生徒に講師のNotionやGoogleシートへの権限を要求しない。配布用コピーと本人の設定参照を使う。

GitHub連携だけで取得する場合、APIが返すbase64を復号した実ファイルのバイトをハッシュする。文字列の見た目だけで一致と判断しない。`python3 "<スキルの実ディレクトリ>/scripts/fetch_rules.py" --source-dir "<取得済みリポジトリ>" --cache-dir "<本人用保存先>"` でローカル一式も検証できる。`--source-dir` はネットワーク取得に成功した証拠ではないため取得方法を記録する。

再開時は `--locked-manifest <保存済みの入口JSON>` を指定できる。新規案件に古い入口を黙って流用しない。使える前回版がなければ当該案件を取得待ちにする。取得不能でも本人への質問を重ねず、原因・必要な接続と、進められる独立作業を示す。

スクリプトは検証と取得だけを行い、取得したPython/シェル等を自動実行しない。実行が必要な補助スクリプトは内容と適用範囲を確認し、本人の依頼と実行環境の権限の範囲で使う。

取得成功後は `rules/dots-installation.md` に進む。取得先の `scripts/prepare_office.py` と `templates/pixel-office/template-manifest.json` を使い、完成済みのUIを配置・照合する。取得結果の保存先、使用したルール版、UI表示版、照合結果を記録する。「ダウンロードできた」ことを「本人の管理画面が配信・接続できた」ことと混同しない。
