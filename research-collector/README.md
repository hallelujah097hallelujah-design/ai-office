# リサーチ係（research-collector）

予約したキーワードの下調べを、Cloudflareの中で自動で進める係です。集める作業にAIは使いません。AIは、できあがった下調べメモを1件ずつ受け取って記事を書きます。

[![Deploy to Cloudflare](https://deploy.workers.cloudflare.com/button)](https://deploy.workers.cloudflare.com/?url=https://github.com/hallelujah097hallelujah-design/ai-office/tree/main/research-collector)

## 始め方（最初の1回だけ）

1. YouTubeの鍵を作る。[YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com) を「有効にする」→ [認証情報](https://console.cloud.google.com/apis/credentials) で「認証情報を作成」→「APIキー」。「APIの制限」は YouTube Data API v3 だけを選ぶ
2. 上のボタンを押し、自分のCloudflareとGitHubでログインする
3. `YOUTUBE_API_KEY` に鍵を貼り、作成を押す。データベースと1分ごとの自動実行は、一緒に作られる

鍵は1人1つ、自分で作ります。鍵をチャットやスプレッドシートに書かないでください。

## 毎日の流れ（自動）

1. 予約したキーワードを順番に下調べする（1記事20分ほど）
2. AIが定期タスクで動き、`research_next` で次の1件を受け取る
3. 記事を書いて下書きか公開まで進め、`research_done` で報告する
4. 3時間返事がない記事は順番待ちに戻る。3回続いたら「要確認」にして、ほかの記事を先に進める

## AIが使う道具

| 道具 | すること |
|---|---|
| research_site | サイトの登録（1日の本数・ジャンル・読者） |
| research_add | キーワードをまとめて予約（1回100件まで） |
| research_next | 次に書く記事のメモを受け取る |
| research_done | 書き終えた報告と、確かめた事実の保存 |
| research_back | 書けなかった記事を理由つきで戻す |
| research_status | 進み具合を見る |
| research_add_video | 見つけたリール・TikTokを埋め込み候補に足す |

同じCloudflareのゲートウェイからは、サービスバインディング（`Research`）でつなぎます。AIや自分の画面から直接つなぐときだけ、24文字以上の合言葉を `RESEARCH_TOKEN` に登録します。入口は `/t/合言葉/mcp`、進み具合の画面は `/t/合言葉/board` です。登録しない間、外からの入口は閉じています。

## 決まり

- YouTubeの検索は1日90回で止めます（公式の上限は100回）。1記事1回が基本です
- YouTubeから集めた内容は、記事を書き終えたとき、または22日で消します。自分で確かめた事実（`research_done` の facts）は残ります
- 動画の中身も読みたいときは `GEMINI_API_KEY` を足します（任意）
- Cloudflareの有料プランなら、変数 `PAID_PLAN` に `1` を入れると約3倍速く進みます
- YouTube APIサービスを使っています。[YouTube利用規約](https://www.youtube.com/t/terms)と[Googleプライバシーポリシー](https://policies.google.com/privacy)が適用されます。集めた内容は自分のCloudflareの中だけに置き、配布元には送りません
