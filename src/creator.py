"""Turn an explicitly selected, verified creator archive into local Jarvis records."""

import argparse, json, datetime as dt, os, re
from pathlib import Path


def timestamp(value):
    stamp = dt.datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("Archive timestamps must include a time zone")
    return stamp.isoformat()


def records(folder, owner):
    def read(p):
        return json.loads(p.read_text(encoding="utf8"))

    if not owner or read(folder / "manifest.json")["sec_user_id"] != owner:
        raise ValueError("Archive identity mismatch")
    works = set()
    for v in read(folder / "data/normalized/videos.json"):
        key = str(v["aweme_id"])
        if not re.fullmatch(r"[0-9]{1,24}", key) or key in works:
            raise ValueError("Invalid work ID")
        works.add(key)
        base = dict(
            source="post",
            conversation=key,
            mine=True,
            author="本人",
            at=timestamp(v["published_at"]),
        )
        for tag, title, body in [
            ("caption", "发布文案", v.get("description") or ""),
            ("audio", "机器逐字稿", folder / "transcripts" / key / "raw_text.txt"),
            ("photo", "图文识别", folder / "media/photos" / key / "ocr.md"),
        ]:
            if isinstance(body, Path):
                if not body.is_file():
                    continue
                if not body.resolve().is_relative_to(folder.resolve()):
                    raise ValueError("Outside archive")
                body = body.read_text(encoding="utf8")
            if body.strip():
                yield dict(base, id=key + "-" + tag, title=title, text=title + "｜" + body.strip())
    comments = folder / "data/normalized/comments.jsonl"
    if not comments.exists():
        return
    for line in comments.read_text(encoding="utf8").splitlines():
        if not line.strip():
            continue
        c = json.loads(line)
        key = str(c["aweme_id"])
        if key not in works:
            raise ValueError("Comment without matching work")
        text = (c.get("content") or "").strip()
        if not text:
            continue
        mine = c.get("sec_uid") == owner
        yield dict(
            source="comment",
            conversation=key,
            id=str(c["comment_id"]),
            title="作品评论",
            author="本人" if mine else "评论者（身份未核）",
            mine=mine,
            at=timestamp(c["created_at"]),
            text=text,
            parent=c.get("parent_comment_id"),
            reply_to=c.get("reply_to_reply_id"),
        )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("archive", type=Path)
    ap.add_argument("output", type=Path)
    a = ap.parse_args()
    os.umask(0o077)
    if a.output.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("Keep output outside repository")
    data = [
        json.dumps(r, ensure_ascii=False)
        for r in records(a.archive, os.environ["JARVIS_CREATOR_ID"])
    ]
    with a.output.open("x", encoding="utf8") as out:
        for r in data:
            print(r, file=out)
    print(len(data))
