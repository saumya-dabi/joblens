#!/usr/bin/env python3
"""CloudFront for JobLens (Plan B, task B8): gate function + distribution in front of the EC2 VPC origin.

Idempotent. Reads JOBLENS_ORIGIN_KEY and JOBLENS_VERCEL_PATH_SECRET from ~/.hermes/.env and never prints them;
they end up only inside CloudFront (function code, origin custom header). Uses the AWS CLI profile `joblens`.

  python3 deploy/aws/cloudfront.py            # create/update function, create distribution if missing
  python3 deploy/aws/cloudfront.py --status   # print ids, domain and status

The gate: Vercel rewrites https://getjoblens.vercel.app/<path> to https://<dist>.cloudfront.net/_o/<secret>/<path>.
The viewer-request function strips /_o/<secret> and forwards; any other request gets 403, so nobody can call
CloudFront directly and forge X-Vercel-Forwarded-For (the app's client-IP source, DR-003).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESOURCES = HERE / "resources.conf"
FUNCTION_NAME = "joblens-gate"
COMMENT = "joblens-prod"
CACHING_DISABLED = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
CACHING_OPTIMIZED = "658327ea-f89d-4fab-a63d-7e88639e58f6"
ALL_VIEWER_EXCEPT_HOST = "b689b0a8-53d0-40ab-baf2-68738e2966ac"

GATE_JS = """function handler(event) {
  var req = event.request;
  var p = '/_o/__SECRET__';
  var u = req.uri;
  if (u === p || u.indexOf(p + '/') === 0) {
    var rest = u.substring(p.length);
    req.uri = rest === '' ? '/' : rest;
    return req;
  }
  return { statusCode: 403, statusDescription: 'Forbidden' };
}
"""


def env_secrets() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in Path(os.path.expanduser("~/.hermes/.env")).read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def resources() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in RESOURCES.read_text().splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def set_resource(key: str, value: str) -> None:
    res = resources()
    res[key] = value
    RESOURCES.write_text("".join(f"{k}={v}\n" for k, v in res.items()))


def aws(*args: str, input_json: dict | None = None) -> dict:
    cmd = ["aws", "--profile", "joblens", "--output", "json", *args]
    tmp = None
    if input_json is not None:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
            os.chmod(tmp.name, 0o600)
            json.dump(input_json, tmp)
        cmd = [c.replace("@JSON@", f"file://{tmp.name}") for c in cmd]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    finally:
        if tmp:
            os.unlink(tmp.name)
    if r.returncode != 0:
        raise SystemExit(f"aws {' '.join(args[:2])} failed: {r.stderr.strip()[:500]}")
    return json.loads(r.stdout) if r.stdout.strip() else {}


def ensure_function(secret: str) -> str:
    code = GATE_JS.replace("__SECRET__", secret)
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(code)
        path = f.name
    os.chmod(path, 0o600)
    try:
        cfg = json.dumps(
            {"Comment": "JobLens gate: strip /_o/<secret>, else 403", "Runtime": "cloudfront-js-2.0"}
        )
        try:
            desc = aws("cloudfront", "describe-function", "--name", FUNCTION_NAME, "--stage", "DEVELOPMENT")
            etag = desc["ETag"]
            up = aws(
                "cloudfront",
                "update-function",
                "--name",
                FUNCTION_NAME,
                "--if-match",
                etag,
                "--function-config",
                cfg,
                "--function-code",
                f"fileb://{path}",
            )
            etag = up["ETag"]
        except SystemExit as e:
            if "NoSuchFunctionExists" not in str(e):
                raise
            cr = aws(
                "cloudfront",
                "create-function",
                "--name",
                FUNCTION_NAME,
                "--function-config",
                cfg,
                "--function-code",
                f"fileb://{path}",
            )
            etag = cr["ETag"]
    finally:
        os.unlink(path)
    pub = aws("cloudfront", "publish-function", "--name", FUNCTION_NAME, "--if-match", etag)
    return pub["FunctionSummary"]["FunctionMetadata"]["FunctionARN"]


def find_distribution() -> dict | None:
    lst = aws("cloudfront", "list-distributions")
    for d in lst.get("DistributionList", {}).get("Items") or []:
        if d.get("Comment") == COMMENT:
            return d
    return None


def distribution_config(res: dict[str, str], origin_key: str, fn_arn: str) -> dict:
    fa = {"Quantity": 1, "Items": [{"FunctionARN": fn_arn, "EventType": "viewer-request"}]}
    all_methods = {
        "Quantity": 7,
        "Items": ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"],
        "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]},
    }
    base_behaviour = {
        "TargetOriginId": "ec2-vpc",
        "ViewerProtocolPolicy": "redirect-to-https",
        "AllowedMethods": all_methods,
        "Compress": True,
        "FunctionAssociations": fa,
        "SmoothStreaming": False,
        "FieldLevelEncryptionId": "",
        "LambdaFunctionAssociations": {"Quantity": 0},
        "TrustedSigners": {"Enabled": False, "Quantity": 0},
        "TrustedKeyGroups": {"Enabled": False, "Quantity": 0},
    }
    default = dict(
        base_behaviour, CachePolicyId=CACHING_DISABLED, OriginRequestPolicyId=ALL_VIEWER_EXCEPT_HOST
    )
    static = dict(
        base_behaviour,
        PathPattern="/static/*",
        CachePolicyId=CACHING_OPTIMIZED,
        OriginRequestPolicyId=ALL_VIEWER_EXCEPT_HOST,
    )
    return {
        "CallerReference": f"joblens-prod-{int(time.time())}",
        "Comment": COMMENT,
        "Enabled": True,
        "PriceClass": "PriceClass_200",
        "HttpVersion": "http2and3",
        "IsIPV6Enabled": True,
        "Origins": {
            "Quantity": 1,
            "Items": [
                {
                    "Id": "ec2-vpc",
                    "DomainName": res["PRIVATE_DNS"],
                    "OriginPath": "",
                    "CustomHeaders": {
                        "Quantity": 1,
                        "Items": [{"HeaderName": "X-JobLens-Origin-Key", "HeaderValue": origin_key}],
                    },
                    "VpcOriginConfig": {
                        "VpcOriginId": res["VPC_ORIGIN_ID"],
                        "OriginReadTimeout": 60,
                        "OriginKeepaliveTimeout": 5,
                    },
                    "ConnectionAttempts": 3,
                    "ConnectionTimeout": 10,
                }
            ],
        },
        "DefaultCacheBehavior": default,
        "CacheBehaviors": {"Quantity": 1, "Items": [static]},
        "ViewerCertificate": {"CloudFrontDefaultCertificate": True, "MinimumProtocolVersion": "TLSv1.2_2021"},
        "Restrictions": {"GeoRestriction": {"RestrictionType": "none", "Quantity": 0}},
    }


def main(argv: list[str]) -> int:
    res = resources()
    if "--status" in argv:
        d = find_distribution()
        print(
            json.dumps(
                {
                    "function": FUNCTION_NAME,
                    "distribution": d and {"id": d["Id"], "domain": d["DomainName"], "status": d["Status"]},
                },
                indent=1,
            )
        )
        return 0
    sec = env_secrets()
    origin_key, path_secret = sec.get("JOBLENS_ORIGIN_KEY", ""), sec.get("JOBLENS_VERCEL_PATH_SECRET", "")
    if len(origin_key) < 32 or len(path_secret) < 24:
        raise SystemExit(
            "JOBLENS_ORIGIN_KEY / JOBLENS_VERCEL_PATH_SECRET missing or too short in ~/.hermes/.env"
        )
    fn_arn = ensure_function(path_secret)
    print("function published:", FUNCTION_NAME)
    d = find_distribution()
    if d is None:
        cfg = distribution_config(res, origin_key, fn_arn)
        out = aws(
            "cloudfront",
            "create-distribution-with-tags",
            "--distribution-config-with-tags",
            "@JSON@",
            input_json={
                "DistributionConfig": cfg,
                "Tags": {"Items": [{"Key": "Project", "Value": "joblens"}]},
            },
        )
        d = out["Distribution"]
        print("distribution created")
    set_resource("CF_DISTRIBUTION_ID", d["Id"])
    set_resource("CF_DOMAIN", d["DomainName"])
    print(json.dumps({"id": d["Id"], "domain": d["DomainName"], "status": d["Status"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
