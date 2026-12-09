/** Fictional, clearly labeled examples. Never treat these as production jobs or metrics. */
const created = Date.now();
const ago = seconds => new Date(created - seconds * 1000).toISOString();
const labels = { worker: '社員A', peer: '社員B', supervisor: '上司' };
const job = (id, title, department, state, role, detail = {}) => ({
  id, title, department, state, role, assignee: labels[role], run_id: 'demo-' + id,
  started_at: ago(720), heartbeat_at: ago(1), updated_at: ago(20), artifact_url: null,
  evidence_ref: 'サンプルの判断記録です。実際の調査・記事・公開結果ではありません。',
  next_action: '担当者の確認後、同僚と上司のチェックを経て次の部署へ引き継ぎます。',
  blocked_reason: null,
  logs: [
    { at: ago(620), actor: labels[role], kind: 'reason', text: '見本：検索する人が知りたいことを一つに絞り、既存記事と重なる内容は先に確認しました。' },
    { at: ago(300), actor: '同僚', kind: 'review', text: '見本：採用した理由と、採用を見送った理由が読者に説明できるかを確認しています。' },
  ], ...detail,
});

export const demoOffice = {
  schema_version: 1, mode: 'demo', office_name: 'AIオフィス', updated_at: ago(1),
  floors: [
    {
      id: 'living', label: '1F', name: '暮らしのノート', domain: '', theme: 'mint',
      description: '生活をちょっと便利に。調べる・書く・届けるが見えるフロア。',
      jobs: [
        job('living-intent', '小さな部屋の収納｜検索意図を調査', 'research', 'working', 'worker', { next_action: '公式情報と検索結果を照合し、収納用品の選び方に検索意図を絞ります。' }),
        job('living-keywords', '口コミと評判を一つの記事へ整理', 'research', 'peer_review', 'peer'),
        job('living-draft', 'キッチン収納の記事を執筆', 'writing', 'working', 'worker', { next_action: '見出しごとに根拠を添え、使う場面が伝わる具体例を追加します。' }),
        job('living-edit', '記事の構成と根拠を確認', 'writing', 'peer_review', 'peer'),
        job('living-outline', '執筆ルールの最終チェック', 'writing', 'supervisor_review', 'supervisor'),
        job('living-image', '収納の工夫を伝える画像を制作', 'images', 'working', 'worker'),
        job('living-image-review', '画像の見やすさと本文との一致', 'images', 'peer_review', 'peer'),
        job('living-fact', '料金と販売条件の出典を照合', 'review', 'supervisor_review', 'supervisor'),
        job('living-publish', '公開前に提携リンクを確認', 'publishing', 'decision_required', 'worker', {
          blocked_reason: '見本：使用する提携リンクが未設定です。公開を止め、この案件だけ設定待ちにしています。',
          next_action: 'リンク設定が完了したら公開前チェックから再開します。',
          logs: [{ at: ago(70), actor: '公開部の上司', kind: 'blocked', text: '見本：リンクが未設定なので公開を保留しました。他の部署の作業は継続できます。' }],
        }),
        job('living-links', '週次の内部リンク点検', 'maintenance', 'working', 'worker', { next_action: '関連性のある記事同士をつなぎ、同じ検索意図の重複記事がないか確認します。' }),
      ],
    },
    {
      id: 'travel', label: '2F', name: '旅のしおり', domain: '', theme: 'blue',
      description: '旅先の選び方と準備を、順番にわかりやすく。',
      jobs: [
        job('travel-genre', '季節の旅行テーマを選定', 'research', 'completed', 'supervisor'),
        job('travel-draft', '週末旅行の持ち物リスト', 'writing', 'working', 'worker'),
        job('travel-peer', '初心者に伝わる表現を確認', 'writing', 'peer_review', 'peer'),
        job('travel-images', '持ち物の図解を準備', 'images', 'queued', 'worker'),
        job('travel-facts', '施設の営業時間を確認', 'review', 'blocked', 'peer', { blocked_reason: '見本：公式サイトに次の営業期間がまだ載っていないため、施設情報だけ確認待ちです。' }),
        job('travel-published', '旅の準備ガイド', 'publishing', 'published', 'worker'),
        job('travel-expiry', '期間終了後の情報更新', 'maintenance', 'paused', 'worker', { blocked_reason: '見本：このフロアの保守作業は一時停止中です。キャラクターも動きません。' }),
      ],
    },
    {
      id: 'subscription', label: '3F', name: 'サブスク研究室', domain: '', theme: 'lavender',
      description: 'ASP型の運営例。新規記事を止めても、保守と検証は続けます。',
      jobs: [
        job('sub-topics', '次のテーマは検証結果を見て判断', 'research', 'paused', 'worker', { blocked_reason: '見本：50記事に到達した想定です。新規記事の追加方針を確認するまで待機します。' }),
        job('sub-writing', '追加記事の制作を一時停止', 'writing', 'paused', 'worker'),
        job('sub-images', '新規画像の依頼待ち', 'images', 'queued', 'worker'),
        job('sub-review', '比較条件の月次確認', 'review', 'supervisor_review', 'supervisor'),
        job('sub-release', '修正済み記事の再公開チェック', 'publishing', 'peer_review', 'peer'),
        job('sub-rewrite', '料金改定に合わせたリライト', 'maintenance', 'working', 'worker', { next_action: '確認できた最新の料金を比較表と本文の両方に反映します。' }),
        job('sub-links', '案内リンクと内部リンクを点検', 'maintenance', 'peer_review', 'peer'),
      ],
    },
  ],
};
