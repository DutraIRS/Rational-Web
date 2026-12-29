#!/usr/bin/env bash
# Every deploy of the static pages: write the files, copy them, and drop the old copies from CloudFront.
set -euo pipefail
source "$(dirname "$0")/settings.sh"
bucket=guestbook-site-$ACCOUNT

python front.py --export site/
# scripts first, and the old ones stay: pages that browsers kept from before ask for them
aws s3 sync site/_rational/c "s3://$bucket/_rational/c"
aws s3 sync site/ "s3://$bucket" --delete --exclude "_rational/c/*"
if [ -f site/sw.js ]; then # an installable app: the browser must ask for these two each time
    aws s3 cp site/sw.js "s3://$bucket/sw.js" --cache-control no-cache --content-type text/javascript
    aws s3 cp site/manifest.webmanifest "s3://$bucket/manifest.webmanifest" --cache-control no-cache \
        --content-type application/manifest+json
fi
distribution=$(aws cloudfront list-distributions \
    --query "DistributionList.Items[?Comment=='guestbook'].Id | [0]" --output text)
aws cloudfront create-invalidation --distribution-id "$distribution" --paths "/*"
