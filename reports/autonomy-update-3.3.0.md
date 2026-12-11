# 3.3.0 自走・公開委任・実行体制・鍵の渡し方の変更記録

作成日: 2026-12-10（対象範囲と優先順位を2026-12-11に追加）

## 目的

3.2.0では、運営Dotが「未確認」のまま止まる、公開の直前で許可待ちになる、1記事に14回以上の別実行が必要で詰まる、の3点が毎日の稼働を止めていた。3.3.0はこの3点を直し、あわせて、サイトの中の作業を任せるための鍵の渡し方を決めた。画像ブランドの初回採用、導入の順番、定期起動の回数、稼働量の数値、型の追加は変更していない。

## 変更

| 項目 | 変更したファイル | 内容 |
|---|---|---|
| 未確認で止まらない | `rules/autonomy.md`（新規）、`rules/operating-model.md`、`rules/orchestration.md`、`rules/onboarding.md`、`rules/article-production.md`、`rules/knowledge-priority.md`、`rules/learning-log.md`、`templates/decision-record.json`、`templates/schedule-prompts.md` | 未確認は運営Dotが解消方法と期限を付けて自分で解消する。迷うことは仮決めして記録する。本人へ返す事柄を9項目に限定し、`decision_required` はその事柄だけに使う。本人への連絡は1日1回のまとめにする |
| 公開の許可を最初に確定 | `rules/permissions.md`、`rules/publishing.md`、`rules/dots-installation.md`、`rules/onboarding.md`、`templates/permission-editorial.json`（新規）、`templates/dot-setup.md`（新規）、`templates/floor.json` | 標準委任（`editorial_standard`）の定型文と記録のひな形を追加。生徒が最初に送る依頼文へ公開・更新の一文を入れた。Dot本体の継続指示・プラグイン権限・カスタムルールを1回の本人操作にまとめた。委任が未記録のフロアは公開だけ保留し、確認を1件にまとめる |
| 実行回数を減らす | `rules/orchestration.md`、`rules/operating-model.md`、`rules/article-production.md`、`rules/publishing.md`、`rules/image-production.md`、`rules/maintenance.md`、`rules/office-page.md`、`templates/handoff.json`、`templates/floor.json`、`scripts/validate_handoff.py`、`tests/test_controls.py` | `review_level` を追加。`standard`（`traffic` 型の既定）は制作の1実行と、別の実行の検品（合格なら同じ実行で公開）。`full`（ASP型の既定、構造保護対象）は従来の社員A・社員B・上司・監査。次回の定期起動も別の実行として数え、確認の担当を起動できないときは検品待ちに置いて制作を進める。`standard` フロアは週1本の抜き取り再確認を行う |
| 鍵を安全に渡す | `rules/access-keys.md`（新規）、`templates/access-setup.md`（新規）、`rules/permissions.md`、`rules/autonomy.md`、`rules/onboarding.md`、`rules/dots-installation.md`、`templates/floor.json`、`templates/permission-editorial.json` | 鍵・パスワード・APIキーを会話や台帳で受け取らない。Dotが作った公開鍵だけを本人がサーバーへ登録する方式を第一にし、文字列の鍵は本人がDotのパソコンへ直接入力する。サーバー内の作業は `server_ops` として標準委任と分け、変更前の書き出しと変更後の確認を条件にした。接続・書き込み権限の不足と、2回の起動をまたいで進まない詰まりは社長室へ上げる |
| ほかの指示と干渉しない | `rules/scope-and-priority.md`（新規）、`bootstrap/ai-office/SKILL.md`、`agents/openai.yaml`、`rules/operating-model.md`、`rules/knowledge-priority.md`、`rules/onboarding.md`、`rules/autonomy.md`、`rules/dots-installation.md`、`templates/company.json`、`templates/dot-setup.md`、`templates/schedule-prompts.md`、`README.md`、`tests/test_controls.py` | AIオフィスが扱うのは本人が選んだサイトだけにした（`office_scope.sites`）。そのサイトの仕事では、実行環境の必須制約 → 本人がAIオフィスあてに出した指示 → AIオフィスの規定 → 導入前からの一般的な指示・記憶・ほかのスキル、の順に従う。AIオフィスの予定は「AIオフィス｜」で始まる名前にし、それ以外は変更しない。既存の定期作業との重なりを棚卸しし、止めるかは本人が決める。サイトの追加・削除・一時停止の言い方を決めた。初回はつながっているサイトの候補から本人が選ぶ |
| 起動スキル | `bootstrap/ai-office/SKILL.md`、`agents/openai.yaml`、`references/bootstrap.md`、`README.md` | 進め方の原則を冒頭に追加し、上記3点に合わせた。ローダー（`fetch_rules.py`）は変更していない。ローダー版は3.0.0のまま |

変えていない原則：見ていないものを見たと記録しない。実行環境の本人認証と必須の承認を回避しない。確かめられない事実を本文に残さない。検品を飛ばして公開しない。構造保護対象は `full` で扱い、本人の決裁を要する。

## 実施した確認

| 確認 | 結果 |
|---|---|
| `python3 -B -m unittest discover -s tests -p 'test_*.py'` | 58件すべて合格（既存48件、追加10件） |
| `node --test tests/pixel-state.test.mjs` | 10件すべて合格。共通UIの7ファイルは変更していない |
| `scripts/prepare_office.py install` / `verify` | 一致 |
| `scripts/build_release.py --version 3.3.0` | 94ファイルの版一覧と生徒向けZIPを生成 |
| 新しい起動スキル（生成したZIPから展開）で、公開後を模したローカルのリポジトリを取得・検証 | 94ファイルを検証 |
| 3.2.0の起動スキルで同じリポジトリを取得・検証 | 94ファイルを検証（既存の導入先も3.3.0を取得できる） |
| 手動公開後を模した状態で `scripts/auto_release.py --no-push` | `unchanged`（以後の自動配布は止まらない） |

## 未実施

- GitHub上の `main` への反映と、`manifest.json` の切り替え。反映後に、GitHubからの入口→固定コミット→版一覧→各ファイルの取得を確認すること。
- 実際のDotでの導入と1記事の通し確認。`standard` の2実行で記事が公開まで進むこと、承認待ちが減ることは、実環境で確かめること。
- Dot本体の設定画面の名称は2026-12-10時点の公式資料に基づく。画面は各自の環境で確認すること。
- 運営Dotのクラウドのパソコンから、サーバーのSSH（エックスサーバーは10022番）へ接続できるかは未確認。`rules/access-keys.md` の接続テストで確かめ、できない場合は同じ規定の別の方法へ切り替えること。
