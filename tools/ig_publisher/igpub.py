#!/usr/bin/env python3
"""Publish Reels to Instagram through the official Content Publishing API.

Standard library only. Credentials come from the environment:
  IG_ACCESS_TOKEN  long-lived Instagram user access token (required)
  IG_USER_ID       Instagram professional account id (default: "me")
  IG_API_BASE      default https://graph.instagram.com
  IG_MEDIA_BASE    public base URL the media files are served from
                   (default: raw.githubusercontent.com for this repo)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
QUEUE_DIR = REPO_ROOT / "queue"
PUBLISHED_DIR = QUEUE_DIR / "published"
DEFAULT_REPO = "a0931771367-byte/how-it-evolved-media"
STALE_AFTER = dt.timedelta(hours=6)
MAX_CAPTION = 2200


class IGError(RuntimeError):
    pass


def _env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if not value:
        raise IGError(f"{name} is not set")
    return value


def api_base() -> str:
    return os.environ.get("IG_API_BASE", "https://graph.instagram.com").rstrip("/")


def user_id() -> str:
    return os.environ.get("IG_USER_ID") or "me"


def media_url(path: str) -> str:
    """Public URL for a file in this repo (or pass through a full URL)."""
    if path.startswith("https://"):
        return path
    base = os.environ.get("IG_MEDIA_BASE")
    if not base:
        repo = os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO)
        ref = os.environ.get("IG_MEDIA_REF") or os.environ.get("GITHUB_SHA") or "main"
        base = f"https://raw.githubusercontent.com/{repo}/{ref}"
    return base.rstrip("/") + "/" + urllib.parse.quote(path.lstrip("/"))


def call(method: str, path: str, params: dict | None = None) -> dict:
    params = {k: v for k, v in (params or {}).items() if v is not None}
    params["access_token"] = _env("IG_ACCESS_TOKEN")
    url = f"{api_base()}/{path.lstrip('/')}"
    data = None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(params)
    else:
        data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        try:
            err = json.loads(body).get("error", {})
            detail = f"{err.get('message')} (code {err.get('code')}, subcode {err.get('error_subcode')})"
        except (ValueError, AttributeError):
            detail = body[:300]
        raise IGError(f"{method} {path} failed with HTTP {exc.code}: {detail}") from None
    except urllib.error.URLError as exc:
        raise IGError(f"{method} {path} failed: {exc.reason}") from None


def account() -> dict:
    return call("GET", user_id(), {"fields": "user_id,username,account_type"})


def publishing_limit() -> dict:
    data = call("GET", f"{user_id()}/content_publishing_limit", {"fields": "quota_usage,config"})
    return (data.get("data") or [{}])[0]


def recent_media(limit: int = 10) -> list[dict]:
    data = call("GET", f"{user_id()}/media", {"fields": "id,caption,timestamp,permalink", "limit": limit})
    return data.get("data", [])


def find_duplicate(caption: str, within: dt.timedelta = dt.timedelta(hours=24)) -> dict | None:
    """A post with the same caption published recently, if any."""
    now = dt.datetime.now(dt.timezone.utc)
    for item in recent_media():
        if (item.get("caption") or "").strip() != caption.strip():
            continue
        ts = item.get("timestamp", "")
        try:
            when = dt.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S%z")
        except ValueError:
            return item
        if now - when <= within:
            return item
    return None


def wait_for_container(container_id: str, timeout: int = 600, interval: int = 5) -> None:
    deadline = time.monotonic() + timeout
    while True:
        info = call("GET", container_id, {"fields": "status_code,status"})
        code = info.get("status_code")
        if code == "FINISHED":
            return
        if code in ("ERROR", "EXPIRED"):
            raise IGError(f"container {container_id} is {code}: {info.get('status')}")
        if time.monotonic() >= deadline:
            raise IGError(f"container {container_id} still {code} after {timeout}s")
        time.sleep(interval)


def publish_reel(video: str, caption: str, cover: str | None = None,
                 first_comment: str | None = None, share_to_feed: bool = True,
                 dry_run: bool = False) -> dict:
    if len(caption) > MAX_CAPTION:
        raise IGError(f"caption is {len(caption)} characters, the limit is {MAX_CAPTION}")
    if cover and not cover.lower().endswith((".jpg", ".jpeg")):
        raise IGError("cover must be a JPEG file")
    params = {
        "media_type": "REELS",
        "video_url": media_url(video),
        "cover_url": media_url(cover) if cover else None,
        "caption": caption,
        "share_to_feed": "true" if share_to_feed else "false",
    }
    if dry_run:
        return {"dry_run": True, "would_post": params, "first_comment": first_comment}

    container = call("POST", f"{user_id()}/media", params)["id"]
    wait_for_container(container)
    media_id = call("POST", f"{user_id()}/media_publish", {"creation_id": container})["id"]
    result = {"media_id": media_id, "published_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    try:
        result["permalink"] = call("GET", media_id, {"fields": "permalink"}).get("permalink")
    except IGError as exc:
        result["permalink_error"] = str(exc)
    if first_comment:
        try:
            result["comment_id"] = call("POST", f"{media_id}/comments", {"message": first_comment})["id"]
        except IGError as exc:
            # The Reel is already live; a failed comment must not look like a failed post.
            result["comment_error"] = str(exc)
    return result


def refresh_token() -> dict:
    return call("GET", "refresh_access_token", {"grant_type": "ig_refresh_token"})


# ---------------------------------------------------------------- queue

def load_queue() -> list[dict]:
    entries = []
    for path in sorted(QUEUE_DIR.glob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        entry.setdefault("id", path.stem)
        entry["_file"] = path.name
        entries.append(entry)
    return entries


def validate_entry(entry: dict) -> list[str]:
    problems = []
    for key in ("publish_at", "video", "caption"):
        if not entry.get(key):
            problems.append(f"missing {key}")
    if entry.get("publish_at"):
        try:
            when = dt.datetime.fromisoformat(entry["publish_at"])
            if when.tzinfo is None:
                problems.append("publish_at needs a UTC offset, such as +08:00")
        except ValueError:
            problems.append("publish_at is not an ISO 8601 time")
    for key in ("video", "cover"):
        value = entry.get(key)
        if value and not value.startswith("https://") and not (REPO_ROOT / value).is_file():
            problems.append(f"{key} file not found: {value}")
    cover = entry.get("cover")
    if cover and not cover.lower().endswith((".jpg", ".jpeg")):
        problems.append("cover must be a JPEG file")
    if len(entry.get("caption", "")) > MAX_CAPTION:
        problems.append(f"caption is over {MAX_CAPTION} characters")
    return problems


def record_path(entry_id: str) -> pathlib.Path:
    return PUBLISHED_DIR / f"{entry_id}.json"


def run_due(lookahead_minutes: int = 30, dry_run: bool = False, now: dt.datetime | None = None) -> list[dict]:
    """Publish queue entries that are due. Waits for entries due within the lookahead."""
    now = now or dt.datetime.now(dt.timezone.utc)
    horizon = now + dt.timedelta(minutes=lookahead_minutes)
    outcomes = []
    for entry in load_queue():
        eid = entry["id"]
        if record_path(eid).exists():
            continue
        problems = validate_entry(entry)
        if problems:
            outcomes.append({"id": eid, "status": "invalid", "problems": problems})
            continue
        when = dt.datetime.fromisoformat(entry["publish_at"])
        if when > horizon:
            continue
        if now - when > STALE_AFTER:
            outcomes.append({"id": eid, "status": "missed", "publish_at": entry["publish_at"]})
            continue
        try:
            if not dry_run:
                duplicate = find_duplicate(entry["caption"])
                if duplicate:
                    record = {"id": eid, "status": "already_posted", "media_id": duplicate.get("id"),
                              "permalink": duplicate.get("permalink")}
                    _write_record(eid, record)
                    outcomes.append(record)
                    continue
                delay = (when - dt.datetime.now(dt.timezone.utc)).total_seconds()
                if delay > 0:
                    print(f"waiting {int(delay)}s until {entry['publish_at']} for {eid}", flush=True)
                    time.sleep(delay)
            result = publish_reel(entry["video"], entry["caption"], entry.get("cover"),
                                  entry.get("first_comment"), entry.get("share_to_feed", True), dry_run)
            record = {"id": eid, "status": "dry_run" if dry_run else "published", **result}
            if not dry_run:
                _write_record(eid, record)
            outcomes.append(record)
        except IGError as exc:
            outcomes.append({"id": eid, "status": "failed", "error": str(exc)})
    return outcomes


def _write_record(entry_id: str, record: dict) -> None:
    PUBLISHED_DIR.mkdir(parents=True, exist_ok=True)
    record_path(entry_id).write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ------------------------------------------------------------------ CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="verify the token and show today's publishing quota")
    sub.add_parser("validate", help="check every queue entry without calling Instagram")
    sub.add_parser("refresh-token", help="extend the long-lived token")
    due = sub.add_parser("run-due", help="publish queue entries that are due")
    due.add_argument("--lookahead", type=int, default=30, metavar="MINUTES")
    due.add_argument("--dry-run", action="store_true")
    pub = sub.add_parser("publish", help="publish one Reel right now")
    pub.add_argument("--video", required=True)
    pub.add_argument("--caption-file", required=True)
    pub.add_argument("--cover")
    pub.add_argument("--first-comment")
    pub.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    try:
        if args.cmd == "check":
            out = {"account": account(), "publishing_limit": publishing_limit()}
        elif args.cmd == "validate":
            out = [{"id": e["id"], "publish_at": e.get("publish_at"),
                    "published": record_path(e["id"]).exists(),
                    "problems": validate_entry(e)} for e in load_queue()]
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1 if any(e["problems"] for e in out) else 0
        elif args.cmd == "refresh-token":
            data = refresh_token()
            changed = data.get("access_token") != os.environ.get("IG_ACCESS_TOKEN")
            out = {"expires_in_days": round(data.get("expires_in", 0) / 86400, 1), "token_changed": changed}
        elif args.cmd == "run-due":
            out = run_due(args.lookahead, args.dry_run)
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1 if any(o["status"] in ("failed", "invalid", "missed") for o in out) else 0
        else:
            caption = pathlib.Path(args.caption_file).read_text(encoding="utf-8").strip()
            out = publish_reel(args.video, caption, args.cover, args.first_comment, dry_run=args.dry_run)
    except IGError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
