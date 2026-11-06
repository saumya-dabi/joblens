#!/usr/bin/env python3
"""Alerts inbox infrastructure for JobLens: SES receiving on alerts.joblens.club -> S3 incoming/ -> EC2 poller.

Idempotent. Uses the AWS CLI profile `joblens` (user joblens-deployer) in ap-south-1. Creates or updates, in order:

1. S3 bucket joblens-inbound-788575282739 (only when head-bucket says it is missing): public access blocked,
   ObjectOwnership BucketOwnerEnforced, SSE-S3, lifecycle 1 day on incoming/, bucket policy letting
   ses.amazonaws.com put objects into incoming/ for this account's joblens-alerts receipt rule only.
2. SES identity alerts.joblens.club with BYODKIM (selector jl1). The private key is read from
   ~/.hermes/secrets/joblens-inbound/dkim-private-pkcs1.pem, goes to the CLI through a 0600 temp file
   (--cli-input-json) that is deleted right after, and is never printed (shown as <private key>).
3. Receipt rule joblens-alerts. If a rule set is already active the rule goes into it (another project's rules
   keep working); otherwise rule set joblens-inbound is created, gets the rule and is made active. The bucket and its
   policy come first because SES checks that it can write to the bucket when the rule is saved.

IAM is not touched (done once with the owner's root session: inline policy joblens-alerts-inbox on role
joblens-ec2-role). --check compares it with ec2_role_policy() when the deployer may read it, else says "unknown".

  python3 deploy/aws/inbound.py             # apply
  python3 deploy/aws/inbound.py --dry-run   # read-only calls, print what would change
  python3 deploy/aws/inbound.py --check     # one line per piece + DNS; exit 0 only when all are ok

DNS (GoDaddy, by hand): MX alerts -> 10 inbound-smtp.ap-south-1.amazonaws.com and
TXT jl1._domainkey.alerts -> the contents of dkim-txt-value.txt.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path

PROFILE = "joblens"
REGION = "ap-south-1"
ACCOUNT = "788575282739"
DOMAIN = "alerts.joblens.club"
BUCKET = f"joblens-inbound-{ACCOUNT}"
PREFIX = "incoming/"
RULE_NAME = "joblens-alerts"
RULE_SET = "joblens-inbound"
SELECTOR = "jl1"
EC2_ROLE = "joblens-ec2-role"
EC2_POLICY = "joblens-alerts-inbox"
MX_WANT = f"10 inbound-smtp.{REGION}.amazonaws.com."
DNS_SERVER = "@8.8.8.8"
SECRETS = Path("~/.hermes/secrets/joblens-inbound").expanduser()
DKIM_KEY = SECRETS / "dkim-private-pkcs1.pem"
DKIM_TXT = SECRETS / "dkim-txt-value.txt"
REDACTED = "<private key>"

Runner = Callable[[list[str]], subprocess.CompletedProcess]
SLEEP = time.sleep


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError as e:
        return subprocess.CompletedProcess(cmd, 127, "", str(e))


# ---------------------------------------------------------------- what the pieces should look like


def bucket_policy() -> dict:
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "AllowSESPutIncoming",
                "Effect": "Allow",
                "Principal": {"Service": "ses.amazonaws.com"},
                "Action": "s3:PutObject",
                "Resource": f"arn:aws:s3:::{BUCKET}/{PREFIX}*",
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": ACCOUNT},
                    "ArnLike": {
                        "aws:SourceArn": f"arn:aws:ses:{REGION}:{ACCOUNT}:receipt-rule-set/*:receipt-rule/{RULE_NAME}"
                    },
                },
            }
        ],
    }


def ec2_role_policy() -> dict:
    """The poller's rights on the instance role: list incoming/, read and delete incoming/* (nothing else)."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "ListIncoming",
                "Effect": "Allow",
                "Action": "s3:ListBucket",
                "Resource": f"arn:aws:s3:::{BUCKET}",
                "Condition": {"StringLike": {"s3:prefix": f"{PREFIX}*"}},
            },
            {
                "Sid": "ReadDeleteIncoming",
                "Effect": "Allow",
                "Action": ["s3:GetObject", "s3:DeleteObject"],
                "Resource": f"arn:aws:s3:::{BUCKET}/{PREFIX}*",
            },
        ],
    }


def receipt_rule() -> dict:
    return {
        "Name": RULE_NAME,
        "Enabled": True,
        "TlsPolicy": "Optional",
        "Recipients": [DOMAIN],
        "ScanEnabled": True,
        "Actions": [{"S3Action": {"BucketName": BUCKET, "ObjectKeyPrefix": PREFIX}}],
    }


def public_access_block() -> dict:
    return {
        "BlockPublicAcls": True,
        "IgnorePublicAcls": True,
        "BlockPublicPolicy": True,
        "RestrictPublicBuckets": True,
    }


def ownership_controls() -> dict:
    return {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]}


def encryption_config() -> dict:
    return {
        "Rules": [
            {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}, "BucketKeyEnabled": True}
        ]
    }


def lifecycle_config() -> dict:
    return {
        "Rules": [
            {
                "ID": "expire-incoming-1-day",
                "Status": "Enabled",
                "Filter": {"Prefix": PREFIX},
                "Expiration": {"Days": 1},
                "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1},
            }
        ]
    }


def read_private_key(path: Path) -> str:
    """The base64 body of the PEM key, armour and newlines stripped (what SES BYODKIM wants)."""
    if not Path(path).is_file():
        raise SystemExit(f"DKIM private key not found: {path}")
    lines = Path(path).read_text().splitlines()
    return "".join(ln.strip() for ln in lines if ln.strip() and not ln.startswith("-----"))


def dkim_p(txt: str) -> str:
    """The p= tag of a DKIM TXT value; DNS answers come quoted and split into 255-byte chunks."""
    flat = "".join(txt.replace('"', "").split())
    for tag in flat.split(";"):
        if tag.startswith("p="):
            return tag[2:]
    return ""


def _norm(v):
    """Policy JSON as AWS may return it: single-item lists become scalars, lists sorted, Sid ignored."""
    if isinstance(v, dict):
        return {k: _norm(x) for k, x in v.items() if k != "Sid"}
    if isinstance(v, list):
        items = [_norm(x) for x in v]
        if len(items) == 1:
            return items[0]
        return sorted(items, key=lambda x: json.dumps(x, sort_keys=True))
    return v


def policy_covers(actual: dict | str, wanted: dict) -> bool:
    """True when every statement of `wanted` is in `actual` (same meaning, any order)."""
    doc: dict = json.loads(urllib.parse.unquote(actual)) if isinstance(actual, str) else actual
    stmts = doc.get("Statement") or []
    if isinstance(stmts, dict):
        stmts = [stmts]
    have = {json.dumps(_norm(s), sort_keys=True) for s in stmts}
    return all(json.dumps(_norm(s), sort_keys=True) in have for s in wanted["Statement"])


def _subset(want, got) -> bool:
    if isinstance(want, dict):
        return isinstance(got, dict) and all(_subset(v, got.get(k)) for k, v in want.items())
    if isinstance(want, list):
        return (
            isinstance(got, list)
            and len(want) == len(got)
            and all(_subset(a, b) for a, b in zip(want, got, strict=True))
        )
    return want == got


def rule_matches(got: dict | None) -> bool:
    return got is not None and _subset(receipt_rule(), got)


# ---------------------------------------------------------------- AWS CLI


class Aws:
    def __init__(self, runner: Runner, dry_run: bool = False, secret: str = ""):
        self.runner, self.dry_run, self.secret = runner, dry_run, secret

    def redact(self, text: str) -> str:
        return text.replace(self.secret, REDACTED) if self.secret else text

    def call(self, *args: str) -> subprocess.CompletedProcess:
        cmd = ["aws", "--profile", PROFILE, "--region", REGION, "--output", "json", *args]
        return self.runner(cmd)

    def fail(self, args: tuple[str, ...], r: subprocess.CompletedProcess) -> SystemExit:
        return SystemExit(f"aws {' '.join(args[:2])} failed: {self.redact((r.stderr or '').strip())[:500]}")

    def read(self, *args: str) -> dict:
        r = self.call(*args)
        if r.returncode != 0:
            raise self.fail(args, r)
        return json.loads(r.stdout) if r.stdout.strip() else {}

    def try_read(self, *args: str) -> tuple[bool, dict, str]:
        r = self.call(*args)
        if r.returncode != 0:
            return False, {}, self.redact(r.stderr or "")
        return True, (json.loads(r.stdout) if r.stdout.strip() else {}), ""

    def write(self, *args: str, shown: tuple[str, ...] | None = None, input_json: dict | None = None) -> dict:
        """A changing call. Dry run: print it (`shown` replaces argv that would carry a secret) and do nothing."""
        if self.dry_run:
            print("would run: aws " + " ".join(shlex.quote(a) for a in (shown or args)))
            return {}
        path = None
        if input_json is not None:
            fd, path = tempfile.mkstemp(prefix="joblens-inbound-", suffix=".json")
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "w") as fh:
                    json.dump(input_json, fh)
            except BaseException:
                os.unlink(path)
                raise
            args = (*args, "--cli-input-json", f"file://{path}")
        try:
            r = self.call(*args)
        finally:
            if path:
                os.unlink(path)
        if r.returncode != 0:
            raise self.fail(args, r)
        print("done: aws " + " ".join(args[:2]))
        return json.loads(r.stdout) if r.stdout.strip() else {}


# ---------------------------------------------------------------- apply / dry run


def ensure_bucket(aws: Aws) -> None:
    r = aws.call("s3api", "head-bucket", "--bucket", BUCKET)
    if r.returncode != 0:
        err = r.stderr or ""
        if not any(s in err for s in ("(404)", "Not Found", "NoSuchBucket")):
            raise aws.fail(("s3api", "head-bucket"), r)
        print(f"bucket {BUCKET}: missing")
        aws.write(
            "s3api",
            "create-bucket",
            "--bucket",
            BUCKET,
            "--create-bucket-configuration",
            f"LocationConstraint={REGION}",
        )
    else:
        print(f"bucket {BUCKET}: exists")
    j = json.dumps
    aws.write(
        "s3api",
        "put-public-access-block",
        "--bucket",
        BUCKET,
        "--public-access-block-configuration",
        j(public_access_block()),
    )
    aws.write(
        "s3api",
        "put-bucket-ownership-controls",
        "--bucket",
        BUCKET,
        "--ownership-controls",
        j(ownership_controls()),
    )
    aws.write(
        "s3api",
        "put-bucket-encryption",
        "--bucket",
        BUCKET,
        "--server-side-encryption-configuration",
        j(encryption_config()),
    )
    aws.write(
        "s3api",
        "put-bucket-lifecycle-configuration",
        "--bucket",
        BUCKET,
        "--lifecycle-configuration",
        j(lifecycle_config()),
    )
    aws.write("s3api", "put-bucket-policy", "--bucket", BUCKET, "--policy", j(bucket_policy()))


def ensure_identity(aws: Aws, key_path: Path) -> None:
    key = read_private_key(key_path)
    aws.secret = key
    shown_attrs = f"DomainSigningSelector={SELECTOR},DomainSigningPrivateKey={REDACTED}"
    ok, ident, err = aws.try_read("sesv2", "get-email-identity", "--email-identity", DOMAIN)
    if not ok:
        if "NotFoundException" not in err:
            raise SystemExit(f"aws sesv2 get-email-identity failed: {err.strip()[:500]}")
        print(f"identity {DOMAIN}: missing")
        aws.write(
            "sesv2",
            "create-email-identity",
            shown=(
                "sesv2",
                "create-email-identity",
                "--email-identity",
                DOMAIN,
                "--dkim-signing-attributes",
                shown_attrs,
            ),
            input_json={
                "EmailIdentity": DOMAIN,
                "DkimSigningAttributes": {"DomainSigningSelector": SELECTOR, "DomainSigningPrivateKey": key},
            },
        )
        return
    dk = ident.get("DkimAttributes") or {}
    if dk.get("SigningAttributesOrigin") == "EXTERNAL" and dk.get("Tokens") == [SELECTOR]:
        print(f"identity {DOMAIN}: BYODKIM {SELECTOR} up to date (DKIM {dk.get('Status')})")
        return
    print(
        f"identity {DOMAIN}: DKIM origin {dk.get('SigningAttributesOrigin')}, switching to BYODKIM {SELECTOR}"
    )
    aws.write(
        "sesv2",
        "put-email-identity-dkim-signing-attributes",
        shown=(
            "sesv2",
            "put-email-identity-dkim-signing-attributes",
            "--email-identity",
            DOMAIN,
            "--signing-attributes-origin",
            "EXTERNAL",
            "--signing-attributes",
            shown_attrs,
        ),
        input_json={
            "EmailIdentity": DOMAIN,
            "SigningAttributesOrigin": "EXTERNAL",
            "SigningAttributes": {"DomainSigningSelector": SELECTOR, "DomainSigningPrivateKey": key},
        },
    )


def _rule_write(aws: Aws, op: str, rule_set: str) -> None:
    """create/update-receipt-rule; retried briefly while S3 has not yet propagated the new bucket policy."""
    for attempt in range(6):
        try:
            aws.write("ses", op, "--rule-set-name", rule_set, "--rule", json.dumps(receipt_rule()))
            return
        except SystemExit as e:
            if "InvalidS3Configuration" not in str(e) or attempt == 5:
                raise
            SLEEP(10)


def ensure_rule(aws: Aws) -> None:
    active = aws.read("ses", "describe-active-receipt-rule-set")
    name = (active.get("Metadata") or {}).get("Name")
    if name:
        rules = active.get("Rules") or []
        activate = False
        print(f"rule set {name}: active, adding/updating {RULE_NAME} in it")
    else:
        name, activate, rules = RULE_SET, True, []
        sets = aws.read("ses", "list-receipt-rule-sets").get("RuleSets") or []
        if any(s.get("Name") == RULE_SET for s in sets):
            rules = (
                aws.read("ses", "describe-receipt-rule-set", "--rule-set-name", RULE_SET).get("Rules") or []
            )
            print(f"rule set {RULE_SET}: exists, not active")
        else:
            print("no active rule set")
            aws.write("ses", "create-receipt-rule-set", "--rule-set-name", RULE_SET)
    got = next((r for r in rules if r.get("Name") == RULE_NAME), None)
    if got is None:
        _rule_write(aws, "create-receipt-rule", name)
    elif not rule_matches(got):
        _rule_write(aws, "update-receipt-rule", name)
    else:
        print(f"receipt rule {RULE_NAME}: up to date")
    if activate:
        aws.write("ses", "set-active-receipt-rule-set", "--rule-set-name", name)


def apply(aws: Aws, key_path: Path) -> int:
    ensure_bucket(aws)
    ensure_identity(aws, key_path)
    ensure_rule(aws)
    print("dry run: nothing changed" if aws.dry_run else "applied; run --check (DNS may take a while)")
    return 0


# ---------------------------------------------------------------- --check


def check(aws: Aws, runner: Runner, txt_path: Path) -> int:
    rows: list[tuple[str, str, str]] = []

    def row(name: str, good: bool | None, detail: str = "") -> None:
        rows.append((name, "unknown" if good is None else ("ok" if good else "FAIL"), detail))

    r = aws.call("s3api", "head-bucket", "--bucket", BUCKET)
    row(
        "bucket", r.returncode == 0, BUCKET if r.returncode == 0 else aws.redact(r.stderr or "").strip()[:120]
    )

    ok, d, err = aws.try_read("s3api", "get-public-access-block", "--bucket", BUCKET)
    row(
        "public block",
        ok and d.get("PublicAccessBlockConfiguration") == public_access_block(),
        err.strip()[:120],
    )

    ok, d, err = aws.try_read("s3api", "get-bucket-ownership-controls", "--bucket", BUCKET)
    own = [x.get("ObjectOwnership") for x in (d.get("OwnershipControls") or {}).get("Rules") or []]
    row("ownership", ok and own == ["BucketOwnerEnforced"], ",".join(map(str, own)) or err.strip()[:120])

    ok, d, err = aws.try_read("s3api", "get-bucket-encryption", "--bucket", BUCKET)
    algs = [
        (x.get("ApplyServerSideEncryptionByDefault") or {}).get("SSEAlgorithm")
        for x in (d.get("ServerSideEncryptionConfiguration") or {}).get("Rules") or []
    ]
    row("encryption", ok and "AES256" in algs, ",".join(map(str, algs)) or err.strip()[:120])

    ok, d, err = aws.try_read("s3api", "get-bucket-lifecycle-configuration", "--bucket", BUCKET)
    life = any(
        x.get("Status") == "Enabled"
        and ((x.get("Filter") or {}).get("Prefix", x.get("Prefix")) == PREFIX)
        and (x.get("Expiration") or {}).get("Days") == 1
        for x in d.get("Rules") or []
    )
    row("lifecycle", ok and life, f"{PREFIX} 1 day" if life else err.strip()[:120])

    ok, d, err = aws.try_read("s3api", "get-bucket-policy", "--bucket", BUCKET)
    row(
        "policy",
        ok and bool(d.get("Policy")) and policy_covers(d["Policy"], bucket_policy()),
        err.strip()[:120],
    )

    ok, d, err = aws.try_read("sesv2", "get-email-identity", "--email-identity", DOMAIN)
    dk = d.get("DkimAttributes") or {}
    good = (
        ok
        and d.get("VerifiedForSendingStatus") is True
        and dk.get("Status") == "SUCCESS"
        and dk.get("SigningAttributesOrigin", "EXTERNAL") == "EXTERNAL"
    )
    detail = (
        f"verified={d.get('VerifiedForSendingStatus')} dkim={dk.get('Status')} "
        f"origin={dk.get('SigningAttributesOrigin')} selector={','.join(dk.get('Tokens') or [])}"
        if ok
        else err.strip()[:120]
    )
    row("identity", good, detail)

    ok, d, err = aws.try_read("ses", "describe-active-receipt-rule-set")
    name = (d.get("Metadata") or {}).get("Name")
    got = next((x for x in d.get("Rules") or [] if x.get("Name") == RULE_NAME), None)
    row(
        "rule set",
        ok and bool(name) and rule_matches(got),
        f"active={name} rule {RULE_NAME}={'ok' if rule_matches(got) else ('drifted' if got else 'missing')}"
        if ok
        else err.strip()[:120],
    )

    ok, d, err = aws.try_read("iam", "get-role-policy", "--role-name", EC2_ROLE, "--policy-name", EC2_POLICY)
    if not ok and "AccessDenied" in err:
        row("ec2 role policy", None, "deployer may not read IAM")
    else:
        row(
            "ec2 role policy",
            ok and policy_covers(d.get("PolicyDocument") or {}, ec2_role_policy()),
            err.strip()[:120],
        )

    r = runner(["dig", "+short", "MX", DOMAIN, DNS_SERVER])
    mx = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
    row("mx", r.returncode == 0 and mx == [MX_WANT], " | ".join(mx) or "no MX")

    want_p = dkim_p(Path(txt_path).read_text()) if Path(txt_path).exists() else ""
    r = runner(["dig", "+short", "TXT", f"{SELECTOR}._domainkey.{DOMAIN}", DNS_SERVER])
    got_p = dkim_p(r.stdout or "")
    row(
        "dkim txt",
        r.returncode == 0 and bool(want_p) and got_p == want_p,
        "matches"
        if got_p and got_p == want_p
        else ("no TXT" if not got_p else "differs from dkim-txt-value.txt"),
    )

    for name, status, detail in rows:
        print(f"{name:<16} {status:<8} {detail}".rstrip())
    return 1 if any(status == "FAIL" for _, status, _ in rows) else 0


def main(argv: list[str], runner: Runner | None = None) -> int:
    p = argparse.ArgumentParser(description="JobLens alerts inbox infrastructure (SES -> S3).")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="read-only calls; print what would change")
    mode.add_argument("--check", action="store_true", help="verify every piece and the DNS records")
    p.add_argument("--dkim-key", type=Path, default=DKIM_KEY)
    p.add_argument("--dkim-txt", type=Path, default=DKIM_TXT)
    args = p.parse_args(argv)
    runner = runner or run
    aws = Aws(runner, dry_run=args.dry_run)
    if args.check:
        return check(aws, runner, args.dkim_txt)
    return apply(aws, args.dkim_key)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
