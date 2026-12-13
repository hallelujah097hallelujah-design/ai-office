# 3.3.0 自走・公開委任・実行体制・鍵の渡し方の変更記録

> 3.3.0は2026-12-11に配布済み。作業票（`scripts/article_job.py`）とそれに伴う検査・進行ボード・ノルマ表・文章と画像の決まりは、3.3.1（2026-12-13）で配布した。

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
| Dotに添付して使う | `bootstrap/ai-office/SKILL.md`、`references/bootstrap.md`、`rules/dots-installation.md`、`README.md` | 標準の導入を「運営Dotに生徒向けZIPを添付し、Dotの中で展開して使う」に変えた。スキル画面への登録は必須にしない（登録したスキルをDotが読み込めない事例があるため）。展開先を台帳と定期作業の指示文に記録し、見つからなければ添付から展開し直し、それもなければ再添付を1回だけ頼む。最初の依頼文も添付前提に変えた |
| 見た目を本人の好みに変える | `rules/office-page.md`、`bootstrap/ai-office/SKILL.md`、`rules/scope-and-priority.md`、`rules/dots-installation.md`、`tests/test_controls.py` | ピクセルオフィスは標準のまま、本人が頼んだときだけ見た目を差し替えられるようにした（10節）。希望の言葉や参考画像を受け付け、データの読み方・フロアと部署と席・状態と動きの対応は変えない。試作を見せてから切り替え、標準へ戻せるようにする。他人の作品やロゴはそのまま写さない |
| 記事の手順を守らせる（作業票） | `scripts/article_job.py`（新規）、`tests/test_article_job.py`（新規）、`bootstrap/ai-office/SKILL.md`、`rules/article-production.md`、`rules/orchestration.md`、`rules/publishing.md`、`rules/autonomy.md`、`rules/operating-model.md`、`rules/scope-and-priority.md`、`rules/dots-installation.md`、`templates/schedule-prompts.md`、`templates/dot-setup.md`、`README.md` | Dotがルールを読まずに記事を書いた事例への対策。記事1本を7工程の作業票で進め、工程ごとに読むもの・集める件数・保存物を表示する。`submit` が成果物を検査し、合格しないと次の工程の指示が出ない。リサーチは検索8・競合5/8・公式・YouTubeと知恵袋が各一覧40/深読み5・事実表5を検査し、届かない件数は理由と試した方法の記録で進める。執筆と装飾は原本の検品スクリプトを自動実行する。画像は実寸を読む。検品は別の実行IDと検品した版のSHA-256を求める。1日のまとめに記事ごとのリサーチ件数を載せる。起動スキルの先頭、日次の指示文、最初の依頼文、継続指示に作業票の使用を入れた |
| 工程ごとに上司が見張る（上司の確認） | `scripts/article_job.py`（上司が作業票を実行し、指示を言い換えずに担当へ渡す。機械の検査に合格したあと、作業票が選んだ対象を上司が自分で開いて確かめる。差し戻し、同じ実行の表示。YouTube・Yahoo!知恵袋の不足は、広い語3つ以上の検索記録を必須にし、上司が同じ語で検索して確かめる）、`tests/test_article_job.py`、`tests/test_controls.py`、`bootstrap/ai-office/SKILL.md`、`rules/article-production.md`、`rules/orchestration.md`、`rules/autonomy.md`、`templates/schedule-prompts.md` | 指示の伝言落ちと、自己申告だけの「確認済み」を防ぐ。上司もAIなので、記入が事実かどうかまでは機械で確かめられない |
| 全サイトの動きを見える化する（進行ボード） | `scripts/article_job.py`（できごとの記録、`progress.html`・`progress.json` の自動生成、`board` コマンド、`--board-dir`、上司が確かめた内容の表示、最後の動きからの時間と30分以上動きなしの知らせ、途中の作業票を出す `status --open`）、`tests/test_article_job.py`、`tests/test_controls.py`、`rules/office-page.md` 11節、`rules/article-production.md`、`rules/scope-and-priority.md`、`rules/autonomy.md`、`bootstrap/ai-office/SKILL.md`、`templates/schedule-prompts.md` | Dotの会話が1本でも、サイトごと・記事ごとの工程、合否、やり直しを1枚で追える。内容は作業票の記録だけから作る。本人が開けるURLに置けるかは、各Dotの配信先しだいで未確認 |
| 複数サイトを毎日のノルマで進める（ノルマ表） | `scripts/article_job.py`（`plan`・`today`、同時に進める上限、サイト別の一覧表示、完了記事のまとめ表示、`--assets`）、`tests/test_article_job.py`、`tests/test_controls.py`、`rules/article-production.md`、`rules/image-production.md`、`rules/office-page.md`、`rules/scope-and-priority.md`、`bootstrap/ai-office/SKILL.md`、`templates/schedule-prompts.md` | サイトごとに1日の本数を決め、途中の記事を先に、空いた枠で新しい記事を始める。公式素材の使用は本人が許可済みを標準にし、許諾の確認で止まらない。Dotが5件を並行で進められるかは未確認 |
| 公開した記事のレビューで見つかった弱点を検査にする | `scripts/article_job.py`（読者の疑問と見出しの対応、導入文の答え、レビューへのリンク禁止、公式スクリーンショット、デザイン見本、サイトごとの画像寸法、alt・カテゴリー・スラッグ・内部リンク、`start --redo`、上司への質問の追加、LSI・PAAの収集と本文との照合、上位記事にない情報、キーワードの種類ごとの必須の話題、装飾の下限、手順のスクリーンショット、タイトルと説明文、FAQブロック、`plan --hints-file`、検索する人の条件（必須・希望）、強い言い方の根拠、確認日と変えた点の記録、別の記事にするキーワードの自動追加、答えになっている一文の記録、よくある質問3問以上、余白だらけのスクリーンショットの不合格、レビューの出どころ表記の禁止、作り直しではURLを変えない）、`tests/test_article_job.py`、`tests/test_controls.py`、`rules/article-production.md`、`rules/image-production.md`、`rules/scope-and-priority.md`、`bootstrap/ai-office/SKILL.md` | 55点と評価された記事の原因（場合分けの構成、導入文に答えがない、スクリーンショットなし、画像の質、altなし、未分類、番号つきスラッグ、内部リンクなし）を、次の記事から機械的に止める。画像の見た目そのものは、上司の確認と見本に頼る |
| 機械が書いたような、ぶつ切りの文章を通さない | `scripts/article_job.py`（文章の読みやすさの検査、文体見本 `plan --voice-add`・`--voice-url`、上司の通読の質問、`start --redo --reuse-research`）、`sources/article-skills/yamaken-seo-writing/`（`references/writing.md`・`references/check_delivery.md`・`SKILL.md`）、`rules/article-production.md`、`rules/scope-and-priority.md`、`tests/` | 段落ごとに正式名称を言い直す決まりが、1文ごとの改行と商品名始まりの段落を生んでいたため、見出しの直下だけに改めた。本人が読みやすいと選んだ記事と、ぶつ切りと指摘された記事を同じ数え方で比べ、合格の基準を数で決めた |
| 読者に任せる記事・文字だけの画像を通さない | `scripts/article_job.py`（「聞きましょう」の割合、調査メモの混入、解約記事の必須の話題2件、同じサイトの記事へのテイスト合わせ、スクリーンショットなしを上司が自分で試す確認、内部リンクなしの記録）、`sources/article-skills/yamaken-seo-writing/references/writing.md`、`rules/article-production.md`、`rules/image-production.md`、`tests/` | 公式に答えがあるのに「電話で聞きましょう」と書く、調査の限界を本文に書く、スクリーンショットなし・内部リンクなしを理由だけで通す、サイトの既存記事と違うテイストで作る、という抜け道が実際の記事で使われたため、数と上司の再確認で閉じた |
| 起動スキル | `bootstrap/ai-office/SKILL.md`、`agents/openai.yaml`、`references/bootstrap.md`、`README.md` | 進め方の原則を冒頭に追加し、上記3点に合わせた。ローダー（`fetch_rules.py`）は変更していない。ローダー版は3.0.0のまま |

変えていない原則：見ていないものを見たと記録しない。実行環境の本人認証と必須の承認を回避しない。確かめられない事実を本文に残さない。検品を飛ばして公開しない。構造保護対象は `full` で扱い、本人の決裁を要する。

## 実施した確認

| 確認 | 結果 |
|---|---|
| `python3 -B -m unittest discover -s tests -p 'test_*.py'` | 120件すべて合格（既存48件、追加72件。うち作業票54件） |
| `node --test tests/pixel-state.test.mjs` | 10件すべて合格。共通UIの7ファイルは変更していない |
| `scripts/prepare_office.py install` / `verify` | 一致 |
| `scripts/build_release.py --version 3.3.0` | 95ファイルの版一覧と生徒向けZIPを生成 |
| 新しい起動スキル（生成したZIPから展開）で、公開後を模したローカルのリポジトリを取得・検証 | 95ファイルを検証 |
| 3.2.0の起動スキルで同じリポジトリを取得・検証 | 95ファイルを検証（既存の導入先も3.3.0を取得できる） |
| 手動公開後を模した状態で `scripts/auto_release.py --no-push` | `unchanged`（以後の自動配布は止まらない） |

## 未実施

- GitHub上の `main` への反映と、`manifest.json` の切り替え。反映後に、GitHubからの入口→固定コミット→版一覧→各ファイルの取得を確認すること。
- 実際のDotでの導入と1記事の通し確認。`standard` の2実行で記事が公開まで進むこと、承認待ちが減ることは、実環境で確かめること。
- Dot本体の設定画面の名称は2026-12-10時点の公式資料に基づく。画面は各自の環境で確認すること。
- 運営Dotのクラウドのパソコンから、サーバーのSSH（エックスサーバーは10022番）へ接続できるかは未確認。`rules/access-keys.md` の接続テストで確かめ、できない場合は同じ規定の別の方法へ切り替えること。
