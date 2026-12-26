"""
Publish and pull versioned artifact releases on Cloudflare R2 (S3-compatible).

Layout per channel ("data" or "models"):
  {channel}/releases/{version}/<relpath>
  {channel}/releases/{version}/manifest.json
  {channel}/latest.json            written last; readers only follow this pointer

Env: R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET
     (optional R2_ENDPOINT_URL overrides the endpoint derived from R2_ACCOUNT_ID).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.artifact_manifest import CHANNEL_FILES, missing_required  # noqa: E402

CHANNELS = ("data", "models")
DEFAULT_KEEP_RELEASES = 5
LATEST_NAME = "latest.json"
RELEASE_MANIFEST_NAME = "manifest.json"
# Served without auth by public-data-worker; never put anything private under this prefix.
PUBLIC_PREFIX = "public/"
UPCOMING_SNAPSHOT_KEY = PUBLIC_PREFIX + "upcoming_games.json"
NEWS_SNAPSHOT_KEY = PUBLIC_PREFIX + "news.json"
NEWS_SNAPSHOT_FILE = "data/raw/news_latest.json"


class R2SyncError(RuntimeError):
    pass


def _log(message: str) -> None:
    print(f"[r2_sync] {message}", file=sys.stderr)


def _check_channel(channel: str) -> None:
    if channel not in CHANNELS:
        raise ValueError(f"Unknown channel {channel!r}; expected one of {CHANNELS}")


def _endpoint_url() -> str | None:
    override = os.getenv("R2_ENDPOINT_URL", "").strip()
    if override:
        return override
    account_id = os.getenv("R2_ACCOUNT_ID", "").strip()
    if not account_id:
        return None
    return f"https://{account_id}.r2.cloudflarestorage.com"


def is_configured() -> bool:
    return bool(
        os.getenv("R2_BUCKET", "").strip()
        and os.getenv("R2_ACCESS_KEY_ID", "").strip()
        and os.getenv("R2_SECRET_ACCESS_KEY", "").strip()
        and _endpoint_url()
    )


def get_bucket() -> str:
    bucket = os.getenv("R2_BUCKET", "").strip()
    if not bucket:
        raise R2SyncError("R2_BUCKET is not set")
    return bucket


def get_client():
    if not is_configured():
        raise R2SyncError(
            "R2 is not configured; set R2_ACCOUNT_ID (or R2_ENDPOINT_URL), "
            "R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET"
        )
    import boto3
    from botocore.config import Config

    config_kwargs = {"signature_version": "s3v4", "retries": {"max_attempts": 5, "mode": "standard"}}
    try:
        config = Config(
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            **config_kwargs,
        )
    except TypeError:
        config = Config(**config_kwargs)
    return boto3.client(
        "s3",
        endpoint_url=_endpoint_url(),
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"].strip(),
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"].strip(),
        region_name="auto",
        config=config,
    )


def default_version(channel: str, now: datetime | None = None) -> str:
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    return f"m-{stamp}" if channel == "models" else stamp


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _latest_key(channel: str) -> str:
    return f"{channel}/{LATEST_NAME}"


def _release_prefix(channel: str, version: str) -> str:
    return f"{channel}/releases/{version}/"


def _safe_relpath(rel: str) -> str:
    rel = str(rel).replace("\\", "/")
    parts = PurePosixPath(rel).parts
    if not parts or rel.startswith("/") or ":" in parts[0] or ".." in parts:
        raise R2SyncError(f"Unsafe artifact path in manifest: {rel!r}")
    return rel


def _put_json(client, bucket: str, key: str, payload: dict) -> None:
    client.put_object(
        Bucket=bucket,
        Key=key,
        Body=json.dumps(payload, indent=2).encode("utf-8"),
        ContentType="application/json",
        CacheControl="no-cache",
    )


def _get_json(client, bucket: str, key: str) -> dict | None:
    from botocore.exceptions import ClientError

    try:
        response = client.get_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in ("NoSuchKey", "404", "NotFound"):
            return None
        raise
    return json.loads(response["Body"].read().decode("utf-8"))


def _default_metadata(channel: str, root: Path) -> dict | None:
    if channel != "models":
        return None
    meta_path = root / "models" / "champion_team_model_meta.json"
    if not meta_path.exists():
        return None
    try:
        with meta_path.open("r", encoding="utf-8") as fh:
            return {"champion_meta": json.load(fh)}
    except (OSError, ValueError):
        return None


def check_future_games(root: Path = REPO_ROOT, today: str | None = None) -> tuple[bool, str | None]:
    """True when upcoming_games.csv has at least one GAME_DATE >= today (UTC). Returns (ok, max_date)."""
    import csv

    path = Path(root) / "data" / "raw" / "upcoming_games.csv"
    if not path.exists():
        return False, None
    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    dates = []
    with path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            value = str(row.get("GAME_DATE") or "").strip()[:10]
            if value:
                dates.append(value)
    max_date = max(dates) if dates else None
    return bool(max_date and max_date >= today), max_date


def build_upcoming_snapshot(root: Path = REPO_ROOT, data_version: str | None = None) -> dict:
    """Same game shape as the API's /upcoming-games (incl. start_time); the frontend drops past dates and applies its limit."""
    import csv

    path = Path(root) / "data" / "raw" / "upcoming_games.csv"
    games = []
    with path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            raw_date = str(row.get("GAME_DATE") or "").strip()
            game_date = raw_date[:10]
            # ESPN rows carry the UTC tip-off time ("2026-12-06 00:30:00"); keep it so clients can
            # bucket games by the viewer's local day. Date-only rows have no start_time.
            raw_time = raw_date[11:19] if len(raw_date) >= 16 else ""
            start_time = (
                f"{game_date}T{raw_time if len(raw_time) == 8 else raw_time[:5] + ':00'}Z"
                if raw_time and not raw_time.startswith("00:00") else None
            )
            try:
                home_id = int(float(row["HOME_TEAM_ID"]))
                away_id = int(float(row["AWAY_TEAM_ID"]))
            except (KeyError, TypeError, ValueError):
                continue
            if not game_date:
                continue
            game_id = str(row.get("GAME_ID") or "").strip()
            # The API reads GAME_ID through pandas as an int, so ids are matched without leading zeros.
            if game_id.isdigit():
                game_id = str(int(game_id))
            games.append({
                "game_id": game_id,
                "game_date": game_date,
                "start_time": start_time,
                "home_team_id": home_id,
                "away_team_id": away_id,
                "home_team_abbr": (row.get("HOME_TEAM_ABBR") or "").strip() or None,
                "away_team_abbr": (row.get("AWAY_TEAM_ABBR") or "").strip() or None,
            })
    games.sort(key=lambda game: (game["game_date"], game["game_id"]))
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "data_version": data_version,
        "games": games,
    }


def publish_public_snapshot(root: Path = REPO_ROOT, data_version: str | None = None, client=None) -> dict:
    snapshot = build_upcoming_snapshot(root, data_version=data_version)
    client = client or get_client()
    client.put_object(
        Bucket=get_bucket(),
        Key=UPCOMING_SNAPSHOT_KEY,
        Body=json.dumps(snapshot, separators=(",", ":")).encode("utf-8"),
        ContentType="application/json",
        CacheControl="public, max-age=300",
    )
    _log(f"published {UPCOMING_SNAPSHOT_KEY}: {len(snapshot['games'])} games")
    return snapshot


def publish_public_news(root: Path = REPO_ROOT, client=None) -> dict | None:
    """Copy the news snapshot to public/news.json. Leaves the previous public copy if none exists."""
    path = Path(root) / NEWS_SNAPSHOT_FILE
    if not path.is_file():
        _log(f"no {NEWS_SNAPSHOT_FILE}; leaving {NEWS_SNAPSHOT_KEY} unchanged")
        return None
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _log(f"warning: could not read {NEWS_SNAPSHOT_FILE}: {exc}; leaving {NEWS_SNAPSHOT_KEY} unchanged")
        return None
    if not isinstance(snapshot, dict) or not snapshot.get("items"):
        _log(f"{NEWS_SNAPSHOT_FILE} has no headlines; leaving {NEWS_SNAPSHOT_KEY} unchanged")
        return None
    client = client or get_client()
    client.put_object(
        Bucket=get_bucket(),
        Key=NEWS_SNAPSHOT_KEY,
        Body=json.dumps(snapshot, separators=(",", ":"), ensure_ascii=False).encode("utf-8"),
        ContentType="application/json",
        CacheControl="public, max-age=300",
    )
    _log(f"published {NEWS_SNAPSHOT_KEY}: {len(snapshot['items'])} headlines")
    return snapshot


def publish(
    channel: str,
    version: str | None = None,
    root: Path = REPO_ROOT,
    keep_releases: int = DEFAULT_KEEP_RELEASES,
    metadata: dict | None = None,
    files: list[str] | None = None,
    client=None,
) -> dict:
    """Upload the channel's files as a new release, then point {channel}/latest.json at it."""
    _check_channel(channel)
    root = Path(root)
    version = version or default_version(channel)
    _safe_relpath(version)
    candidates = list(files) if files is not None else list(CHANNEL_FILES[channel])

    present = []
    for rel in candidates:
        rel = _safe_relpath(rel)
        if (root / rel).is_file():
            present.append(rel)
        else:
            _log(f"warning: {channel} file missing, skipping: {rel}")
    missing = missing_required(channel, set(present))
    if missing:
        raise R2SyncError(f"Refusing to publish {channel}: required files missing: {', '.join(missing)}")

    client = client or get_client()
    bucket = get_bucket()
    prefix = _release_prefix(channel, version)
    entries = []
    for rel in present:
        path = root / rel
        digest = sha256_file(path)
        client.upload_file(str(path), bucket, prefix + rel, ExtraArgs={"Metadata": {"sha256": digest}})
        entries.append({"path": rel, "sha256": digest, "bytes": path.stat().st_size})

    manifest = {
        "channel": channel,
        "version": version,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "prefix": prefix,
        "files": entries,
    }
    if metadata is None:
        metadata = _default_metadata(channel, root)
    if metadata:
        manifest["metadata"] = metadata

    _put_json(client, bucket, prefix + RELEASE_MANIFEST_NAME, manifest)
    _put_json(client, bucket, _latest_key(channel), manifest)
    total = sum(item["bytes"] for item in entries)
    _log(f"published {channel} {version}: {len(entries)} files, {total} bytes")

    if keep_releases and keep_releases > 0:
        pruned = prune_releases(channel, keep_releases, client=client)
        if pruned:
            manifest["pruned"] = pruned
    return manifest


def read_latest(channel: str, client=None) -> dict | None:
    _check_channel(channel)
    client = client or get_client()
    return _get_json(client, get_bucket(), _latest_key(channel))


def read_release(channel: str, version: str, client=None) -> dict | None:
    _check_channel(channel)
    client = client or get_client()
    return _get_json(client, get_bucket(), _release_prefix(channel, version) + RELEASE_MANIFEST_NAME)


def list_releases(channel: str, client=None) -> list[dict]:
    """Releases for a channel, oldest first: [{version, last_modified, objects}]."""
    _check_channel(channel)
    client = client or get_client()
    bucket = get_bucket()
    base = f"{channel}/releases/"
    releases: dict[str, dict] = {}
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=base):
        for obj in page.get("Contents", []):
            rest = obj["Key"][len(base):]
            version = rest.split("/", 1)[0]
            if not version:
                continue
            info = releases.setdefault(version, {"version": version, "last_modified": obj["LastModified"], "keys": []})
            info["keys"].append(obj["Key"])
            if obj["LastModified"] > info["last_modified"]:
                info["last_modified"] = obj["LastModified"]
    ordered = sorted(releases.values(), key=lambda item: (item["last_modified"], item["version"]))
    return [
        {"version": item["version"], "last_modified": item["last_modified"].isoformat(), "objects": len(item["keys"]), "_keys": item["keys"]}
        for item in ordered
    ]


def prune_releases(channel: str, keep_releases: int = DEFAULT_KEEP_RELEASES, client=None) -> list[str]:
    """Delete all but the newest `keep_releases` releases. The release latest.json points at is never deleted."""
    _check_channel(channel)
    client = client or get_client()
    bucket = get_bucket()
    releases = list_releases(channel, client=client)
    latest = read_latest(channel, client=client) or {}
    keep = {item["version"] for item in releases[-max(keep_releases, 1):]}
    if latest.get("version"):
        keep.add(latest["version"])
    pruned = []
    for item in releases:
        if item["version"] in keep:
            continue
        keys = item["_keys"]
        for start in range(0, len(keys), 1000):
            batch = [{"Key": key} for key in keys[start:start + 1000]]
            client.delete_objects(Bucket=bucket, Delete={"Objects": batch, "Quiet": True})
        pruned.append(item["version"])
    if pruned:
        _log(f"pruned {channel} releases: {', '.join(pruned)}")
    return pruned


def rollback(channel: str, version: str, client=None) -> dict:
    """Point {channel}/latest.json at an existing older release."""
    client = client or get_client()
    manifest = read_release(channel, version, client=client)
    if not manifest:
        raise R2SyncError(f"No release manifest for {channel} {version}")
    _put_json(client, get_bucket(), _latest_key(channel), manifest)
    _log(f"{channel} latest.json now points at {version}")
    return manifest


def fetch_latest(
    channel: str,
    dest_root: Path = REPO_ROOT,
    current_version: str | None = None,
    client=None,
) -> dict:
    """
    Download the latest release of a channel into dest_root.

    Files are downloaded to a temp dir under dest_root, all sha256 hashes are verified,
    then each file is moved into place with os.replace. Files whose local sha256 already
    matches are not re-downloaded. Returns {channel, version, changed, files, downloaded}.
    """
    _check_channel(channel)
    client = client or get_client()
    bucket = get_bucket()
    latest = read_latest(channel, client=client)
    if not latest or not latest.get("version"):
        _log(f"no {channel}/latest.json in bucket {bucket}")
        return {"channel": channel, "version": None, "changed": False, "files": [], "downloaded": []}

    version = str(latest["version"])
    files = latest.get("files") or []
    result = {"channel": channel, "version": version, "changed": False, "files": files, "downloaded": []}
    if current_version is not None and version == current_version:
        return result

    dest_root = Path(dest_root)
    dest_root.mkdir(parents=True, exist_ok=True)
    prefix = latest.get("prefix") or _release_prefix(channel, version)
    staged = []
    tmp_dir = Path(tempfile.mkdtemp(prefix=f".r2_{channel}_", dir=dest_root))
    try:
        for entry in files:
            rel = _safe_relpath(entry["path"])
            target = dest_root / rel
            if target.is_file() and sha256_file(target) == entry["sha256"]:
                continue
            tmp_path = tmp_dir / rel
            tmp_path.parent.mkdir(parents=True, exist_ok=True)
            client.download_file(bucket, prefix + rel, str(tmp_path))
            digest = sha256_file(tmp_path)
            if digest != entry["sha256"]:
                raise R2SyncError(
                    f"sha256 mismatch for {channel} {version} {rel}: expected {entry['sha256']}, got {digest}"
                )
            staged.append((rel, tmp_path, target))

        for rel, tmp_path, target in staged:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp_path, target)
            result["downloaded"].append(rel)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    result["changed"] = True
    _log(f"pulled {channel} {version}: {len(result['downloaded'])} of {len(files)} files updated")
    return result


def _channels_arg(value: str) -> list[str]:
    return list(CHANNELS) if value == "all" else [value]


def main(argv: list[str] | None = None) -> int:
    try:
        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env")
    except ImportError:
        pass

    parser = argparse.ArgumentParser(description="Publish/pull versioned artifacts on Cloudflare R2")
    sub = parser.add_subparsers(dest="command", required=True)

    pub = sub.add_parser("publish", help="Upload a new release and update latest.json")
    pub.add_argument("--channel", choices=CHANNELS, required=True)
    pub.add_argument("--version", default=None)
    pub.add_argument("--root", default=str(REPO_ROOT))
    pub.add_argument("--keep", type=int, default=DEFAULT_KEEP_RELEASES, help="Releases to keep (0 disables pruning)")
    pub.add_argument("--metadata", default=None, help="Path to a JSON file stored under latest.json 'metadata'")
    pub.add_argument(
        "--require-future-games",
        action="store_true",
        help="Refuse to publish data unless upcoming_games.csv has a GAME_DATE >= today (UTC)",
    )

    pub_public = sub.add_parser(
        "publish-public", help=f"Write the public schedule snapshot to {UPCOMING_SNAPSHOT_KEY}"
    )
    pub_public.add_argument("--root", default=str(REPO_ROOT))
    pub_public.add_argument("--data-version", default=None)
    pub_public.add_argument("--output", default=None, help="Write the snapshot to this file instead of R2")

    pull = sub.add_parser("pull", help="Download the latest release into the repo tree")
    pull.add_argument("--channel", choices=CHANNELS + ("all",), required=True)
    pull.add_argument("--dest", default=str(REPO_ROOT))

    sub.add_parser("status", help="Print latest.json for both channels")

    releases = sub.add_parser("releases", help="List stored releases for a channel")
    releases.add_argument("--channel", choices=CHANNELS, required=True)

    rb = sub.add_parser("rollback", help="Point latest.json at an older release")
    rb.add_argument("--channel", choices=CHANNELS, required=True)
    rb.add_argument("--version", required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "publish":
            if args.require_future_games and args.channel == "data":
                ok, max_date = check_future_games(Path(args.root))
                if not ok:
                    _log(f"refusing to publish data: no upcoming game dated today or later (latest GAME_DATE={max_date})")
                    return 2
            metadata = None
            if args.metadata:
                with open(args.metadata, "r", encoding="utf-8") as fh:
                    metadata = json.load(fh)
            manifest = publish(
                args.channel,
                version=args.version,
                root=Path(args.root),
                keep_releases=args.keep,
                metadata=metadata,
            )
            print(json.dumps({k: manifest[k] for k in ("channel", "version", "created_at_utc")} | {"files": len(manifest["files"])}, indent=2))
        elif args.command == "publish-public":
            if args.output:
                snapshot = build_upcoming_snapshot(Path(args.root), data_version=args.data_version)
                with open(args.output, "w", encoding="utf-8") as fh:
                    json.dump(snapshot, fh, separators=(",", ":"))
            else:
                snapshot = publish_public_snapshot(Path(args.root), data_version=args.data_version)
                news = publish_public_news(Path(args.root))
            print(json.dumps({
                "key": UPCOMING_SNAPSHOT_KEY,
                "games": len(snapshot["games"]),
                "news_key": NEWS_SNAPSHOT_KEY,
                "news_items": len(news["items"]) if news else 0,
            }, indent=2))
        elif args.command == "pull":
            client = get_client()
            for channel in _channels_arg(args.channel):
                result = fetch_latest(channel, dest_root=Path(args.dest), client=client)
                print(json.dumps({k: result[k] for k in ("channel", "version", "changed", "downloaded")}, indent=2))
        elif args.command == "status":
            client = get_client()
            print(json.dumps({channel: read_latest(channel, client=client) for channel in CHANNELS}, indent=2))
        elif args.command == "releases":
            items = list_releases(args.channel)
            print(json.dumps([{k: v for k, v in item.items() if k != "_keys"} for item in items], indent=2))
        elif args.command == "rollback":
            manifest = rollback(args.channel, args.version)
            print(json.dumps({"channel": args.channel, "version": manifest["version"]}, indent=2))
    except R2SyncError as exc:
        _log(f"error: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
