#!/usr/bin/env python3
"""受取前の下書きを私有フォルダへ一度だけ組み立てる。台帳とCMSは更新しない。

Python 3.9+ / POSIX。全実行で同じ --out を使用する。排他の範囲は同じ
ファイルシステムに限る。CMSの実在確認や本番の担当取得は別の工程。
"""
import argparse
import base64
import datetime
import fcntl
import hashlib
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

REQUIRED = {
    "research": {"research.json", "research_db.md", "conclusion.md"},
    "write": {"article.html", "meta.json", "facts_check.json"},
    "finish": {"article_finished.html", "image_requests.md"},
    "images": {"images.json"},
}
DOWNSTREAM = ("draft", "inspect", "publish")
LIMIT = 12 * 1024 * 1024


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(root, name):
    """絶対パスやリンクを経由して作業票の外へ出ない。"""
    rel = Path(name)
    path = root / rel
    require(not rel.is_absolute() and ".." not in rel.parts and path.resolve() == path,
            "ファイルの場所が不正です")
    require(path.is_file() and path.stat().st_size <= LIMIT, "ファイルがないか上限を超えています")
    return path.read_bytes()


def snapshot(folder):
    raw = read(folder, "job.json")
    job = json.loads(raw)
    require(job["job_id"] == folder.name and job["state"] == "working" and job["stage"] == "draft",
            "下書き工程の稼働中の作業票だけを指定してください")
    require(not any(job.get(k) for k in ("redo_of", "pending_publish", "post_id", "recovered",
                                         "take_run", "assigned_to", "hold_kind", "pending_review")),
            "既存投稿または担当・確認待ちの記録があります")
    events = job["events"]
    require(events and (events[-1]["kind"], events[-1]["stage"]) == ("pass", "images"),
            "画像合格直後の未受取に限ります")
    require(all(job["attempts"][s] == 0 for s in DOWNSTREAM)
            and not any(e.get("stage") in DOWNSTREAM or e["kind"] in ("adopt", "permit", "done")
                        for e in events)
            and not any(os.path.lexists(folder / f) for f in
                        ("article_final.html", "inspection.json", "publish.json", "published.json")),
            "入稿以降の受け取り・操作履歴があります")
    wp = read(folder, "wordpress.json")
    require(json.loads(wp) == {
        "is_template": True, "site": job["site_url"], "post_id": None,
        "status": "draft", "featured_media": None, "edit_url": "", "categories": [],
        "slug": "", "internal_links_shortfall": "", "internal_links_checked": [],
        "verified_on": "", "change_note": "", "read_back": {"at": "", "h2": None},
    }, "WordPressの作業票が初期状態ではありません")
    passes = job["passes"]
    require(not any(p["stage"] in DOWNSTREAM for p in passes), "既に入稿されています")
    active = [p for p in passes if not p.get("superseded")]
    require([p["stage"] for p in active] == list(REQUIRED), "上流工程の合格記録が不完全です")
    files = {}
    for item in active:
        approved = item["files"]
        require(REQUIRED[item["stage"]].issubset(approved), "合格ファイルが不足しています")
        for name, digest in item.get("inputs", {}).items():
            require(name in files and sha(files[name]) == digest, "上流入力の照合に失敗しました")
        for name, digest in approved.items():
            data = read(folder, name)
            require(name not in files and sha(data) == digest, "合格ファイルの照合に失敗しました")
            files[name] = data
    evidence = {"job_sha256": sha(raw), "wordpress_template_sha256": sha(wp),
                "approved_sha256": {k: sha(v) for k, v in files.items()}}
    return files, evidence


def image_tag(item, files):
    name = item["file"]
    require(name.startswith("images/") and name.lower().endswith(".webp")
            and name in files and item["alt"].strip(), "合格済みのWebP画像と説明が必要です")
    data = files[name]
    require(data[:4] == b"RIFF" and data[8:12] == b"WEBP" and
            data[12:16] in (b"VP8 ", b"VP8L", b"VP8X") and
            int.from_bytes(data[4:8], "little") == len(data) - 8, "WebP形式が不正です")
    encoded = base64.b64encode(data).decode("ascii")
    return (f'<figure><img src="data:image/webp;base64,{encoded}" '
            f'alt="{html.escape(item["alt"])}"></figure>')


class SafeArticle(HTMLParser):
    """原稿の属性・リンク・埋め込み・コメントを引き継がない。"""
    TAGS = set("p br div span strong b em i h2 h3 h4 ul ol li blockquote table thead tbody "
               "tr th td dl dt dd figure figcaption small code".split())

    def __init__(self, body, files):
        super().__init__()
        self.placements = {item["no"]: item for item in body}
        self.files = files
        self.seen = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.TAGS:
            self.parts.append(f"<{tag}>")

    def handle_endtag(self, tag):
        if tag in self.TAGS and tag != "br":
            self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        self.parts.append(html.escape(data))

    def handle_comment(self, data):
        if not re.match(r"\s*画像\s*[：:]", data):
            return
        match = re.search(r"\bNo\.\s*(\d+)", data, re.I)
        require(match, "画像位置の番号がありません")
        no = int(match.group(1))
        require(no in self.placements and no not in self.seen, "未知または重複の画像位置です")
        self.parts.append(image_tag(self.placements[no], self.files))
        self.seen.append(no)


def render(files):
    spec = json.loads(files["images.json"])
    title = html.escape(json.loads(files["meta.json"])["title"])
    rows = [spec["hero"], *spec["body"]]
    names = [r["file"] for r in rows]
    # 記事に載せない素材（公式画面のスクリーンショット、商品写真・ロゴ）も images/ に入る。画像台帳に記録があるものだけ、掲載画像のほかにあってよい。
    sources = {r.get("file") for key in ("screenshots", "materials")
               for r in (spec.get(key) if isinstance(spec.get(key), list) else []) if isinstance(r, dict)}
    approved = {k for k in files if k.startswith("images/")}
    require(not spec.get("is_template") and len(rows) > 1 and len(names) == len(set(names))
            and [r["no"] for r in rows] == list(range(1, len(rows) + 1))
            and set(names) <= approved and approved - set(names) <= sources,
            "画像台帳と合格画像の対応を確認できません")
    parser = SafeArticle(spec["body"], files)
    parser.feed(files["article_finished.html"].decode("utf-8"))
    parser.close()
    require(parser.seen == list(range(2, len(rows) + 1)), "画像の順番または割付枚数が不正です")
    page = f"""<!doctype html><html lang="ja"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>入稿前確認 | {title}</title>
<style>body{{font:17px/1.85 sans-serif;max-width:44rem;margin:auto;padding:1.25rem;color:#193040;overflow-wrap:anywhere}}
header{{color:#875422}}h1,h2{{line-height:1.45}}h2{{border-left:5px solid #196c67;padding-left:.65rem;margin-top:2em}}
figure{{margin:1.3rem 0}}img{{width:100%;height:auto}}table{{border-collapse:collapse}}th,td{{border:1px solid #ccc;padding:.35em}}</style>
<header>非公開・入稿前の確認用　｜　WordPress未送信</header>
<h1>{title}</h1>{image_tag(rows[0], files)}<article>{''.join(parser.parts)}</article></html>"""
    return page.encode("utf-8"), names


def preview(jobs_dir, job_id, request_id, out):
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,159}", job_id), "作業票IDが不正です")
    require(re.fullmatch(r"test-[0-9a-f]{32}", request_id), "テスト用の受付IDが不正です")
    jobs = Path(jobs_dir).resolve(strict=True)
    folder = jobs / job_id
    root = Path(out).resolve()
    dest = root / job_id
    require(folder.is_dir() and not folder.is_symlink(), "作業票の場所が不正です")
    require(jobs != root and jobs not in root.parents and root not in jobs.parents,
            "出力先は台帳と独立した私有フォルダを指定してください")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(root.stat().st_uid == os.geteuid() and not root.stat().st_mode & 0o022,
            "他の利用者が書き込める出力先は使えません")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if os.path.lexists(dest):
            require(dest.is_dir() and not dest.is_symlink(), "既存の出力先が不正です")
            existing = json.loads(read(dest, "receipt.json"))
            require(existing["job_id"] == job_id and existing["preview_sha256"] ==
                    sha(read(dest, "preview.html")), "既存のプレビューを検証できません")
            return {"status": "already_processed", "request_id": request_id,
                    "original_request_id": existing["request_id"], "job_id": job_id,
                    "preview_sha256": existing["preview_sha256"]}
        files, evidence = snapshot(folder)
        page, names = render(files)
        require(len(page) <= LIMIT, "プレビューの上限を超えています")
        receipt = {**evidence, "job_id": job_id, "request_id": request_id,
                   "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                   "preview_sha256": sha(page), "hero": names[0], "body": names[1:],
                   "wordpress_writes": 0, "ledger_writes": 0}
        tmp = Path(tempfile.mkdtemp(prefix=".preview-", dir=root))
        try:
            (tmp / "preview.html").write_bytes(page)
            (tmp / "receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2),
                                              encoding="utf-8")
            require(snapshot(folder)[1] == evidence, "組み立て中に台帳が変更されました")
            tmp.rename(dest)
        finally:
            if tmp.exists():
                shutil.rmtree(tmp)
        return {"status": "created", "job_id": job_id, "request_id": request_id,
                "approved_files": len(files), "hero": 1, "body": len(names) - 1,
                "preview_sha256": receipt["preview_sha256"]}
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("jobs-dir", "job-id", "request-id", "out"):
        parser.add_argument("--" + key, required=True)
    try:
        result = preview(**vars(parser.parse_args()))
    except (OSError, ValueError, KeyError, AttributeError, TypeError, IndexError) as exc:
        print(json.dumps({"status": "blocked", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
