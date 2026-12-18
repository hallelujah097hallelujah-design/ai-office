# 本文用HTMLパーツ（Gutenberg／SWELL想定）

本文はすべてGutenbergのブロック形式（`<!-- wp:xxx -->`〜`<!-- /wp:xxx -->`）で書く。テーマはSWELLを想定しているが、#1〜#6・#10はどのテーマでも表示できる。サイト設定に色・吹き出しID・クラスの指定があれば、その値に置き換える。SWELL以外のテーマでは #7〜#9 をサイト設定の指定に置き換えるか、通常の段落・リストで書く。

赤太字・黄色マーカー・注意ボックス・画像は③仕上げで入れるので、ここには載せていない。色は赤（`#e60033`）と黄色マーカー、サイトのメインカラーだけを使い、ほかの色を足さない。

---

# 1. 見出し

```html
<!-- wp:heading -->
<h2 class="wp-block-heading">見出し</h2>
<!-- /wp:heading -->

<!-- wp:heading {"level":3} -->
<h3 class="wp-block-heading">見出し</h3>
<!-- /wp:heading -->
```

# 2. 段落・強調

```html
<!-- wp:paragraph -->
<p>本文。<strong>大事なところ</strong>だけ強調する。</p>
<!-- /wp:paragraph -->
```

強調（strong）は1見出しに1〜2か所まで。

# 3. 箇条書き

```html
<!-- wp:list {"className":"is-style-num_circle -list-under-dashed","style":{"color":{"background":"var(--color_main_thin)"}},"fontSize":"small"} -->
<ul class="wp-block-list is-style-num_circle -list-under-dashed has-background has-small-font-size" style="background-color:var(--color_main_thin)"><!-- wp:list-item -->
<li>項目</li>
<!-- /wp:list-item --></ul>
<!-- /wp:list -->
```

順番が大事な手順は番号付きリスト：

```html
<!-- wp:list {"ordered":true} -->
<ol class="wp-block-list"><!-- wp:list-item -->
<li>手順</li>
<!-- /wp:list-item --></ol>
<!-- /wp:list -->
```

囲みボックスの中では装飾なしの `<!-- wp:list -->` / `<ul class="wp-block-list">` を使う。

リストを線で囲うのは③仕上げで行う（ここでは囲まずに書く）。

# 4. 情報の確認日（導入文の後に1回）

```html
<!-- wp:paragraph {"fontSize":"small"} -->
<p class="has-small-font-size">※価格・特典は2026年11月27日時点の情報です。</p>
<!-- /wp:paragraph -->
```

# 5. この記事でわかること（見出しタグは使わない）

冒頭のボックスはこれ1つ。中身は「〜がわかる」ではなく結論そのものを書く（項目数は決めない）。中のリストも線で囲うので、ボックスに灰色の枠線を付けておく。③仕上げでも、別の結論ボックスを足さない。

```html
<!-- wp:group {"style":{"border":{"radius":"8px","width":"1px","color":"#cccccc"},"color":{"background":"var(--color_main_thin)"},"spacing":{"padding":{"top":"20px","bottom":"20px","left":"20px","right":"20px"}}},"layout":{"type":"constrained"}} -->
<div class="wp-block-group has-border-color has-background" style="border-color:#cccccc;border-width:1px;border-radius:8px;background-color:var(--color_main_thin);padding-top:20px;padding-right:20px;padding-bottom:20px;padding-left:20px"><!-- wp:paragraph -->
<p><strong>この記事でわかること</strong></p>
<!-- /wp:paragraph -->

<!-- wp:list -->
<ul class="wp-block-list"><!-- wp:list-item -->
<li>具体的な結論</li>
<!-- /wp:list-item --></ul>
<!-- /wp:list --></div>
<!-- /wp:group -->
```

# 6. テーブル

```html
<!-- wp:table {"className":"has-xs-font-size"} -->
<figure class="wp-block-table has-xs-font-size"><table><thead><tr><th>見出し</th><th>見出し</th></tr></thead><tbody><tr><th scope="row">項目</th><td>内容</td></tr></tbody></table></figure>
<!-- /wp:table -->
```

tbodyの1列目は `<th scope="row">`。スマホで読めるよう列は4つまで。

# 7. 吹き出し

```html
<!-- wp:loos/balloon {"balloonID":"1"} -->
<p>短いセリフ</p>
<!-- /wp:loos/balloon -->
```

# 8. （注意ボックスは③仕上げで入れる）

# 9. キャンペーンボックス（期間限定の情報をまとめる）

```html
<!-- ▼キャンペーン 終了日：YYYY-MM-DD（終了後は更新か削除） -->
<!-- wp:loos/cap-block {"className":"is-style-onborder_ttl2"} -->
<div class="swell-block-capbox cap_box is-style-onborder_ttl2"><div class="cap_box_ttl"><span>いま開催中のキャンペーン（M月D日時点）</span></div><div class="cap_box_content"><!-- wp:list -->
<ul class="wp-block-list"><!-- wp:list-item -->
<li>〇〇：内容（M月D日まで）</li>
<!-- /wp:list-item --></ul>
<!-- /wp:list --></div></div>
<!-- /wp:loos/cap-block -->
<!-- ▲キャンペーン -->
```

# 10. CTA

```html
<!-- ▼CTA 「AFF_LINK」をアフィリエイトリンクに差し替えてください -->
<!-- wp:group {"className":"cta-box","style":{"border":{"color":"#e60033","width":"2px","radius":"12px"},"color":{"background":"#fff5f5"},"spacing":{"padding":{"top":"24px","bottom":"24px","left":"20px","right":"20px"}}},"layout":{"type":"constrained"}} -->
<div class="wp-block-group cta-box has-border-color has-background" style="border-color:#e60033;border-width:2px;border-radius:12px;background-color:#fff5f5;padding-top:24px;padding-right:20px;padding-bottom:24px;padding-left:20px"><!-- wp:paragraph {"align":"center"} -->
<p class="has-text-align-center"><strong>＼訴求文／</strong></p>
<!-- /wp:paragraph -->

<!-- wp:paragraph {"align":"center"} -->
<p class="has-text-align-center">確認済みのメリット</p>
<!-- /wp:paragraph -->

<!-- wp:buttons {"layout":{"type":"flex","justifyContent":"center"}} -->
<div class="wp-block-buttons"><!-- wp:button {"style":{"color":{"background":"#e60033","text":"#ffffff"},"border":{"radius":"50px"},"typography":{"fontWeight":"700"}}} -->
<div class="wp-block-button"><a class="wp-block-button__link has-text-color has-background wp-element-button" style="border-radius:50px;color:#ffffff;background-color:#e60033;font-weight:700" href="AFF_LINK" target="_blank" rel="noopener sponsored">行動が分かるボタン文言 ▶</a></div>
<!-- /wp:button --></div>
<!-- /wp:buttons --></div>
<!-- /wp:group -->
<!-- ▲CTA -->
```

* `▼CTA`〜`▲CTA` のコメントと `cta-box` クラスは消さない（文字数計測・検品で使う）
* アフィリエイトリンクには必ず `target="_blank" rel="noopener sponsored"`
* テキストリンク：`<a href="AFF_LINK" target="_blank" rel="noopener sponsored">ケノン公式ショップ</a>`

# 11. 画像・装飾の目印

SKILL.md「③仕上げへの目印」の形式で残す。

# 12. PR表記

サイト共通設定で表示するため、本文には入れない（サイト設定に指定があれば従う）。

# 13. 出力前に消すもの

空のブロック、`href=""`、AIの作業メモ。消さないもの：ブロックコメント、CTAコメント、キャンペーンコメント、画像候補・装飾候補の目印、AFF_LINK。
