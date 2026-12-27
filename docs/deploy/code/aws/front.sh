#!/usr/bin/env bash
# Once: a private bucket for the files and a CloudFront distribution in front of it and of the API.
#   bash aws/front.sh guestbook-api.ecs.us-east-1.on.aws
set -euo pipefail
source "$(dirname "$0")/settings.sh"
api=$1
bucket=guestbook-site-$ACCOUNT

aws s3 mb "s3://$bucket"
access=$(aws cloudfront create-origin-access-control --origin-access-control-config \
    "Name=$bucket,SigningProtocol=sigv4,SigningBehavior=always,OriginAccessControlOriginType=s3" \
    --query OriginAccessControl.Id --output text)
aws cloudfront create-function --name guestbook-index --function-code fileb://aws/index.js \
    --function-config Comment=index,Runtime=cloudfront-js-2.0
index=$(aws cloudfront publish-function --name guestbook-index \
    --if-match "$(aws cloudfront describe-function --name guestbook-index --query ETag --output text)" \
    --query FunctionSummary.FunctionMetadata.FunctionARN --output text)

# the long ids are AWS's own policies: CachingOptimized, CachingDisabled and AllViewerExceptHostHeader
distribution=$(aws cloudfront create-distribution --query Distribution.Id --output text --distribution-config '{
    "CallerReference": "guestbook", "Comment": "guestbook", "Enabled": true, "DefaultRootObject": "index.html",
    "Origins": {"Quantity": 2, "Items": [
        {"Id": "files", "DomainName": "'"$bucket.s3.$AWS_REGION.amazonaws.com"'", "OriginAccessControlId": "'"$access"'",
         "S3OriginConfig": {"OriginAccessIdentity": ""}},
        {"Id": "api", "DomainName": "'"$api"'", "CustomOriginConfig": {
            "HTTPPort": 80, "HTTPSPort": 443, "OriginProtocolPolicy": "https-only",
            "OriginSslProtocols": {"Quantity": 1, "Items": ["TLSv1.2"]}}}]},
    "DefaultCacheBehavior": {"TargetOriginId": "files", "ViewerProtocolPolicy": "redirect-to-https", "Compress": true,
        "CachePolicyId": "658327ea-f89d-4fab-a63d-7e88639e58f6",
        "FunctionAssociations": {"Quantity": 1, "Items": [
            {"EventType": "viewer-request", "FunctionARN": "'"$index"'"}]}},
    "CacheBehaviors": {"Quantity": 1, "Items": [
        {"PathPattern": "/api/*", "TargetOriginId": "api", "ViewerProtocolPolicy": "https-only", "Compress": true,
         "AllowedMethods": {"Quantity": 7, "Items": ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]},
         "CachePolicyId": "4135ea2d-6df8-44a3-9df3-4b5a84be39ad",
         "OriginRequestPolicyId": "b689b0a8-53d0-40ab-baf2-68738e2966ac"}]}}')

aws s3api put-bucket-policy --bucket "$bucket" --policy '{"Version": "2012-10-17", "Statement": [{"Effect": "Allow",
    "Principal": {"Service": "cloudfront.amazonaws.com"}, "Action": "s3:GetObject",
    "Resource": "arn:aws:s3:::'"$bucket"'/*", "Condition": {"StringEquals": {
        "AWS:SourceArn": "arn:aws:cloudfront::'"$ACCOUNT:distribution/$distribution"'"}}}]}'
aws cloudfront get-distribution --id "$distribution" --query Distribution.DomainName --output text
