"""Skip redundant scheduled refresh only after a verified successful release.
Manual dispatch remains deliberate. Unavailable or inconsistent evidence never skips.
"""
import json
import os
import re
import tempfile
from datetime import datetime, time, timezone, timedelta
from pathlib import Path
from release_publication import REPO, FILES, EXTRA, coverage_window, api, gh, sha
from pipeline import TZ, MAX_GZ, MAX_XML

HEX64 = re.compile(r"[0-9a-f]{64}")
TAG = re.compile(r"epg-([0-9]{8}T[0-9]{6}Z)-([0-9]+)")
MAX_MANIFEST = 1024 * 1024


def instant(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("timestamp has no timezone")
    return stamp


def require(ok):
    if not ok:
        raise ValueError("incomplete freshness evidence")


def metadata(release):
    require(release["draft"] is False and release["prerelease"] is False)
    tag = TAG.fullmatch(release["tag_name"])
    require(tag is not None)
    assets = release["assets"]
    require(len(assets) == len(FILES + EXTRA))
    assets = {a["name"]: a for a in assets}
    require(set(assets) == set(FILES + EXTRA))
    for asset in assets.values():
        require(asset["state"] == "uploaded" and type(asset["size"]) is int and asset["size"] > 0)
        require(re.fullmatch(r"sha256:[0-9a-f]{64}", asset.get("digest") or "") is not None)
    require(assets["manifest.json"]["size"] <= MAX_MANIFEST)
    require(assets["aliases.json"]["size"] <= 5 * 1024**2)
    return tag, assets


def decide(release, manifest, run, now):
    """Pure verifier: True iff today’s >=09:15 MSK publication actually succeeded."""
    tag, assets = metadata(release)
    local = now.astimezone(TZ)
    day = local.date().isoformat()
    earliest = datetime.combine(local.date(), time(9, 15), TZ)
    gen = instant(manifest["generated_at_utc"])
    tagged = datetime.strptime(tag[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    published = instant(release["published_at"])
    require(manifest["day_msk"] == day and earliest <= gen < tagged + timedelta(seconds=1) and tagged <= published <= now)
    require(gen.astimezone(TZ).date() == local.date() and published.astimezone(TZ).date() == local.date())
    require(manifest["coverage"] == {p: coverage_window(day, p) for p in ("day", "week")})
    require(type(manifest["source_count"]) is int and manifest["source_count"] > 0)
    require(isinstance(manifest["sources"], list) and len(manifest["sources"]) == manifest["source_count"])
    require(run["id"] == int(tag[2]) and run["status"] == "completed" and run["conclusion"] == "success")
    require(run["path"] == ".github/workflows/publish-epg.yml" and run["head_branch"] == "main")
    require(run["event"] in ("schedule", "workflow_dispatch") and run["repository"]["full_name"] == REPO)
    require(instant(run["created_at"]) <= gen <= instant(run["updated_at"]) <= now)
    require(set(manifest["sizes"]) == set(FILES))
    for name in FILES:
        item = manifest["sizes"][name]
        require(type(item["gzip"]) is int and 0 < item["gzip"] < MAX_GZ and item["gzip"] == assets[name]["size"])
        require(type(item["xml"]) is int and 0 < item["xml"] <= MAX_XML)
        require(all(type(item[k]) is int and item[k]>0 for k in ("rows", "channels", "channels_with_rows")))
        require(item["channels_with_rows"] <= item["channels"])
        require(HEX64.fullmatch(item["sha256"]) is not None and assets[name]["digest"] == "sha256:" + item["sha256"])
        require(HEX64.fullmatch(item["schedule_sha256"]) is not None)
    for p in ("day", "week"):
        require(len({manifest["sizes"][n]["schedule_sha256"] for n in FILES if n.startswith(p+"-")}) == 1)
    require(HEX64.fullmatch(manifest["aliases_sha256"]) is not None and assets["aliases.json"]["digest"] == "sha256:" + manifest["aliases_sha256"])
    return True


def should_build(event, now, fetch_api=api, download=gh):
    if event != "schedule":
        return True, "manual dispatch: deliberate build"
    # Cron execution delayed into the next Moscow day before the first slot must not become an early refresh.
    if now.astimezone(TZ).time() < time(9, 15):
        return False, "delayed schedule outside today's refresh window; wait for today's 09:15 slot"
    try:
        release = fetch_api(f"repos/{REPO}/releases/latest")
        tag, assets = metadata(release)
        # Cheap fail-open date check before downloading the small manifest.
        local = now.astimezone(TZ)
        if instant(release["published_at"]).astimezone(TZ).date() != local.date() or instant(release["published_at"]).astimezone(TZ).time() < time(9,15):
            return True, "latest release is before today's primary slot"
        # The successful publication run attests immutable and stable range checks plus README promotion.
        run = fetch_api(f"repos/{REPO}/actions/runs/{tag[2]}")
        with tempfile.TemporaryDirectory() as d:
            download(["release","download",tag[0],"--repo",REPO,"--pattern","manifest.json","--dir",d],seconds=30)
            file = Path(d)/"manifest.json"
            require(file.stat().st_size == assets["manifest.json"]["size"] and "sha256:"+sha(file) == assets["manifest.json"]["digest"])
            manifest=json.loads(file.read_text())
        require(decide(release, manifest, run, now))
        return False, "today's validated publication already succeeded; no source downloads"
    except Exception as err:
        # No response contents, URL, signed query or credential in log.
        return True, "freshness evidence unavailable/incomplete ("+type(err).__name__+"); build normally"


if __name__ == "__main__":
    build, reason = should_build(os.environ.get("GITHUB_EVENT_NAME"), datetime.now(timezone.utc))
    print(reason, flush=True)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        out.write("build=" + str(build).lower() + "\n")
