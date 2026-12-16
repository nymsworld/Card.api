# Uploads part 12's files (update_prices.py's R2_DIR: every Magic and Yu-Gi-Oh! single, too big for git) to the
# public Cloudflare R2 bucket the website and the shop app read them from (R2_PUBLIC, data.kantomisplay.cc).
# Run by daily_pricing.yml after part 12 (or all), before prices_version.json is pushed, so the version never
# names files that aren't there yet. Needs R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY and R2_BUCKET
# (an R2 API token with Object Read & Write on that bucket only), and boto3.
#
# Usage: python publish_r2.py           (part 12's r2/ folder)
#        python publish_r2.py mirror    (step 1 of retiring Card.api, kms-app docs/reference/card-api-retirement.md:
#        the engine's public files in git, copied to the same bucket under site/, so readers can move off GitHub.
#        Unchanged files are skipped (sha256 kept in each object's metadata); prices_version.json goes last, so it
#        never names a file that isn't there yet. JustTCG's condition_market.json is never copied: its terms forbid
#        publishing it.)
import glob
import hashlib
import os
import sys

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

R2_DIR = "r2"
# Readers ask with ?v=<changedAt>, so a short cache is enough and a new file shows up within minutes
CACHE_CONTROL = "public, max-age=300"


MIRROR_PREFIX = "site/"
MIRROR_FILES = ["prices.json", "prices_*.json", "cards/*.json", "stock_catalog.json", "price_history.json",
                "card_ids.json", "standard_reprints.json", "condition_ratios.json"]
MIRROR_LAST = "prices_version.json"
NEVER_PUBLIC = {"condition_market.json"}


def client():
    return boto3.client(
        "s3",
        endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
        # R2 doesn't take the checksums newer boto3 adds to every upload by default (Cloudflare's R2 docs)
        config=Config(retries={"max_attempts": 5, "mode": "standard"},
                      request_checksum_calculation="when_required", response_checksum_validation="when_required"),
    )


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def mirror():
    names = {n.replace(os.sep, "/") for pattern in MIRROR_FILES for n in glob.glob(pattern) if os.path.isfile(n)}
    names = sorted(names - NEVER_PUBLIC - {MIRROR_LAST})
    if os.path.isfile(MIRROR_LAST):
        names.append(MIRROR_LAST)
    s3, bucket, sent = client(), os.environ["R2_BUCKET"], 0
    for name in names:
        digest, key = sha256(name), MIRROR_PREFIX + name
        try:
            if s3.head_object(Bucket=bucket, Key=key).get("Metadata", {}).get("sha256") == digest:
                continue
        except ClientError:
            pass
        s3.upload_file(name, bucket, key, ExtraArgs={"ContentType": "application/json", "CacheControl": CACHE_CONTROL,
                                                      "Metadata": {"sha256": digest}})
        sent += 1
    print(f"Mirrored {sent} of {len(names)} files to R2 ({bucket}/{MIRROR_PREFIX})")


def main():
    names = []
    for root, _, files in os.walk(R2_DIR):
        for name in files:
            if name.endswith(".json"):
                names.append(os.path.relpath(os.path.join(root, name), R2_DIR).replace(os.sep, "/"))
    if not names:
        sys.exit(f"Nothing in {R2_DIR}/ to publish")
    s3 = client()
    bucket = os.environ["R2_BUCKET"]
    # The card files first and the big game files last: a reader that sees a new game file finds its card files
    for key in sorted(names, key=lambda n: (not n.startswith("cards/"), n)):
        s3.upload_file(os.path.join(R2_DIR, key), bucket, key,
                       ExtraArgs={"ContentType": "application/json", "CacheControl": CACHE_CONTROL})
    print(f"Uploaded {len(names)} files to R2 ({bucket})")


if __name__ == "__main__":
    mirror() if sys.argv[1:] == ["mirror"] else main()
