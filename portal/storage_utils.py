import os
from pathlib import Path
from django.conf import settings

def storage_usage_bytes():
    """Best-effort size measurement for the configured default file storage."""
    endpoint = getattr(settings, "S3_ENDPOINT", "")
    access = getattr(settings, "S3_ACCESS", "")
    secret = getattr(settings, "S3_SECRET", "")
    bucket = getattr(settings, "S3_BUCKET", "")
    if endpoint and access and secret:
        import boto3
        from botocore.config import Config
        client = boto3.client("s3", endpoint_url=endpoint, region_name=getattr(settings, "S3_REGION", "ap-south-1"),
                              aws_access_key_id=access, aws_secret_access_key=secret,
                              config=Config(signature_version="s3v4", s3={"addressing_style": "path"}))
        total = 0
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket):
            total += sum(int(item.get("Size", 0)) for item in page.get("Contents", []))
        return total
    root = Path(settings.MEDIA_ROOT)
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file()) if root.exists() else 0

def storage_quota_bytes():
    return int(getattr(settings, "STORAGE_QUOTA_BYTES", 1024 * 1024 * 1024))

def storage_metrics():
    try:
        used = storage_usage_bytes()
        quota = storage_quota_bytes()
        return {"used": used, "quota": quota, "percent": round(used / quota * 100, 1) if quota else 0, "available": max(0, quota-used)}
    except Exception:
        return {"used": None, "quota": storage_quota_bytes(), "percent": None, "available": None}

def upload_is_allowed(file_size):
    metrics = storage_metrics()
    if metrics["used"] is None: return True, "Storage usage could not be checked; verify Supabase Storage configuration."
    if metrics["used"] + int(file_size) > metrics["quota"]:
        return False, "Storage is full. Existing records remain available, but new uploads are blocked until space is freed."
    projected_percent = ((metrics["used"] + int(file_size)) / metrics["quota"] * 100) if metrics["quota"] else 0
    if projected_percent >= 80:
        return True, f"Storage will be approximately {projected_percent:.1f}% full after this upload. Please review unused files."
    return True, ""
