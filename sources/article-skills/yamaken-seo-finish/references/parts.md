# 装飾・画像のHTMLパーツ

どのテーマでも表示できる書き方（Gutenberg標準＋インラインスタイル）を基本にしている。SWELLを使う場合は「SWELL版」に置き換えると、テーマのデザインに合う。サイト設定にクラス名や色の指定があれば、その値に置き換える。

色は赤（`#e60033`）・黄色マーカー・注意ボックスの薄い黄色（`#fff9db`）・グレー（またはサイトのメインカラーの薄い色）だけを使う。

---

# 1. 文字の装飾（3種類）

```html
<!-- 赤太字 -->
<strong><span style="color:#e60033">赤太字にする文</span></strong>

<!-- 黄色マーカー＋太字（どのテーマでも） -->
<strong><mark style="background:linear-gradient(transparent 60%, #fff176 60%);color:inherit">マーカーを引く文</mark></strong>

<!-- 黄色マーカー＋太字（SWELL版） -->
<strong><span class="swl-marker mark_yellow">マーカーを引く文</span></strong>

<!-- 太字 -->
<strong>太字</strong>
```

# 2. リストの囲みと注意ボックス

箇条書き・番号つきリストは、すべて線で囲う。

```html
<!-- wp:group {"style":{"border":{"width":"1px","color":"#cccccc","radius":"6px"},"spacing":{"padding":{"top":"16px","bottom":"16px","left":"20px","right":"20px"}}},"layout":{"type":"constrained"}} -->
<div class="wp-block-group has-border-color" style="border-color:#cccccc;border-width:1px;border-radius:6px;padding-top:16px;padding-right:20px;padding-bottom:16px;padding-left:20px"><!-- wp:list -->
<ul class="wp-block-list"><!-- wp:list-item -->
<li>（項目）</li>
<!-- /wp:list-item --></ul>
<!-- /wp:list --></div>
<!-- /wp:group -->
```

テーマに枠線つきのボックスがあれば、それで囲ってもよい。

注意事項は、背景が薄い黄色の囲みに入れる。

```html
<!-- wp:group {"style":{"border":{"left":{"color":"#e60033","width":"4px"}},"color":{"background":"#fff9db"},"spacing":{"padding":{"top":"16px","bottom":"16px","left":"20px","right":"20px"}}},"layout":{"type":"constrained"}} -->
<div class="wp-block-group has-background" style="border-left-color:#e60033;border-left-width:4px;background-color:#fff9db;padding-top:16px;padding-right:20px;padding-bottom:16px;padding-left:20px"><!-- wp:paragraph -->
<p><strong>注意</strong></p>
<!-- /wp:paragraph -->

<!-- wp:paragraph -->
<p>（本文）</p>
<!-- /wp:paragraph --></div>
<!-- /wp:group -->
```

SWELL版（キャプションボックス）：

```html
<!-- wp:loos/cap-block {"className":"is-style-onborder_ttl"} -->
<div class="swell-block-capbox cap_box is-style-onborder_ttl"><div class="cap_box_ttl"><span>注意</span></div><div class="cap_box_content"><!-- wp:paragraph -->
<p>（本文）</p>
<!-- /wp:paragraph --></div></div>
<!-- /wp:loos/cap-block -->
```

# 3. メリット・デメリット

見出しの背景はグレーだけ（緑・赤などに色分けしない）。中のリストも線で囲うので、列ごとに灰色の枠線を付ける。

```html
<!-- wp:columns -->
<div class="wp-block-columns"><!-- wp:column {"style":{"border":{"width":"1px","color":"#cccccc"},"spacing":{"padding":{"top":"12px","bottom":"12px","left":"16px","right":"16px"}}}} -->
<div class="wp-block-column has-border-color" style="border-color:#cccccc;border-width:1px;padding-top:12px;padding-right:16px;padding-bottom:12px;padding-left:16px"><!-- wp:paragraph {"style":{"color":{"background":"#f5f5f5"}}} -->
<p class="has-background" style="background-color:#f5f5f5"><strong>メリット</strong></p>
<!-- /wp:paragraph -->

<!-- wp:list -->
<ul class="wp-block-list"><!-- wp:list-item -->
<li><strong>（メリット）</strong>：（一言）</li>
<!-- /wp:list-item --></ul>
<!-- /wp:list --></div>
<!-- /wp:column -->

<!-- wp:column {"style":{"border":{"width":"1px","color":"#cccccc"},"spacing":{"padding":{"top":"12px","bottom":"12px","left":"16px","right":"16px"}}}} -->
<div class="wp-block-column has-border-color" style="border-color:#cccccc;border-width:1px;padding-top:12px;padding-right:16px;padding-bottom:12px;padding-left:16px"><!-- wp:paragraph {"style":{"color":{"background":"#f5f5f5"}}} -->
<p class="has-background" style="background-color:#f5f5f5"><strong>デメリット</strong></p>
<!-- /wp:paragraph -->

<!-- wp:list -->
<ul class="wp-block-list"><!-- wp:list-item -->
<li><strong>（デメリット）</strong>：（一言）</li>
<!-- /wp:list-item --></ul>
<!-- /wp:list --></div>
<!-- /wp:column --></div>
<!-- /wp:columns -->
```

# 4. 折りたたみ

```html
<!-- wp:details -->
<details class="wp-block-details"><summary>（タップで開く見出し。例：楽天のエムロック店で下取りを申し込む手順を見る）</summary><!-- wp:paragraph -->
<p>（中身）</p>
<!-- /wp:paragraph --></details>
<!-- /wp:details -->
```

# 5. 画像の目印（画像は、画像を作る担当が作る）

画像を入れる場所には、画像ブロックではなく目印コメントを置く。番号は画像依頼リストと同じにする（image_requests.md #3）。

```html
<!-- 画像：GPT依頼 No.2｜挿絵｜（正式名称つきで何の画像か） -->
```

作った画像をアップロードしたら、目印をこの画像ブロックに置き換える。画像の下に出典のキャプションは付けない（出典は、記事の一番最後にまとめて書く）。

```html
<!-- wp:image {"id":（メディアID）,"sizeSlug":"large","linkDestination":"none"} -->
<figure class="wp-block-image size-large"><img src="（画像URL）" alt="（依頼リストのalt）" class="wp-image-（メディアID）"/></figure>
<!-- /wp:image -->
```

# 6. 目次に戻る

```html
<!-- wp:paragraph {"align":"right","fontSize":"small"} -->
<p class="has-text-align-right has-small-font-size"><a href="#（目次のID。サイト設定の toc_anchor）">⇧目次に戻る</a></p>
<!-- /wp:paragraph -->
```

サイト設定に目次のIDがない場合は入れない。
