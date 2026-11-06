"""deploy/aws/inbound.py: policy builders, --dry-run plan and --check, all with a fake AWS/dig runner.

No real AWS or DNS call is made here: every command goes through FakeRunner, which answers from a table and
records what was called. Test data is fictional.
"""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BUCKET = "joblens-inbound-788575282739"
FAKE_KEY_BODY = "MIIFAKEKEYk7x2m9qpa4ZZZZfictionalPRIVATEkeyMATERIALonly"
TXT_VALUE = "p=MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQfictionalPUBLIC"
RULE_SOURCE_ARN = "arn:aws:ses:ap-south-1:788575282739:receipt-rule-set/*:receipt-rule/joblens-alerts"


def load():
    spec = importlib.util.spec_from_file_location("inbound_infra", ROOT / "deploy" / "aws" / "inbound.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def inbound():
    return load()


@pytest.fixture
def key_files(tmp_path):
    key = tmp_path / "dkim-private-pkcs1.pem"
    key.write_text(
        "-----BEGIN RSA PRIVATE KEY-----\n"
        + FAKE_KEY_BODY[:20]
        + "\n"
        + FAKE_KEY_BODY[20:]
        + "\n-----END RSA PRIVATE KEY-----\n"
    )
    txt = tmp_path / "dkim-txt-value.txt"
    txt.write_text(TXT_VALUE + "\n")
    return key, txt


def ok(stdout: str | dict = "") -> subprocess.CompletedProcess:
    if isinstance(stdout, dict):
        stdout = json.dumps(stdout)
    return subprocess.CompletedProcess([], 0, stdout, "")


def err(stderr: str) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], 254, "", stderr)


NOT_FOUND_BUCKET = "An error occurred (404) when calling the HeadBucket operation: Not Found"
NOT_FOUND_IDENTITY = (
    "An error occurred (NotFoundException) when calling the GetEmailIdentity operation: "
    "Email identity <alerts.joblens.club> does not exist."
)
ACCESS_DENIED = "An error occurred (AccessDenied) when calling the GetRolePolicy operation: not authorized"


class FakeRunner:
    """Answers by the AWS operation (`s3api head-bucket`) or the dig query; records every command."""

    def __init__(self, answers: dict):
        self.answers = answers
        self.calls: list[list[str]] = []
        self.files_seen: dict[str, tuple[int, str]] = {}

    def __call__(self, cmd: list[str]) -> subprocess.CompletedProcess:
        self.calls.append(list(cmd))
        for c in cmd:
            if c.startswith("file://"):
                p = c[len("file://") :]
                self.files_seen[p] = (stat.S_IMODE(os.stat(p).st_mode), Path(p).read_text())
        if cmd[0] == "dig":
            key = "dig " + " ".join(c for c in cmd[1:] if not c.startswith("@") and c != "+short")
        else:
            i = cmd.index("json") + 1  # after --output json
            key = f"{cmd[i]} {cmd[i + 1]}"
        ans = self.answers.get(key, ok(""))
        return ans(cmd) if callable(ans) else ans

    def ops(self) -> list[str]:
        out = []
        for cmd in self.calls:
            if cmd[0] == "aws":
                i = cmd.index("json") + 1
                out.append(f"{cmd[i]} {cmd[i + 1]}")
        return out


def fresh_account() -> dict:
    """Nothing exists yet (the live state on 2026-11-06)."""
    return {
        "s3api head-bucket": err(NOT_FOUND_BUCKET),
        "sesv2 get-email-identity": err(NOT_FOUND_IDENTITY),
        "ses describe-active-receipt-rule-set": ok(""),
        "ses list-receipt-rule-sets": ok({"RuleSets": []}),
    }


READ_ONLY_PREFIXES = ("head-", "get-", "describe-", "list-")


# ---------------------------------------------------------------- policy builders


def test_bucket_policy_lets_only_ses_put_into_incoming_of_this_bucket(inbound):
    pol = inbound.bucket_policy()
    assert pol["Version"] == "2012-10-17"
    (st,) = pol["Statement"]
    assert st["Effect"] == "Allow"
    assert st["Principal"] == {"Service": "ses.amazonaws.com"}
    assert st["Action"] == "s3:PutObject"
    assert st["Resource"] == f"arn:aws:s3:::{BUCKET}/incoming/*"
    assert st["Condition"] == {
        "StringEquals": {"aws:SourceAccount": "788575282739"},
        "ArnLike": {"aws:SourceArn": RULE_SOURCE_ARN},
    }
    assert "arn:aws:s3:::*" not in json.dumps(pol)


def test_ec2_role_policy_is_list_incoming_and_get_delete_incoming_objects(inbound):
    pol = inbound.ec2_role_policy()
    stmts = {s["Sid"]: s for s in pol["Statement"]}
    assert set(stmts) == {"ListIncoming", "ReadDeleteIncoming"}
    lst = stmts["ListIncoming"]
    assert lst["Action"] == "s3:ListBucket"
    assert lst["Resource"] == f"arn:aws:s3:::{BUCKET}"
    assert lst["Condition"] == {"StringLike": {"s3:prefix": "incoming/*"}}
    rd = stmts["ReadDeleteIncoming"]
    assert sorted(rd["Action"]) == ["s3:DeleteObject", "s3:GetObject"]
    assert rd["Resource"] == f"arn:aws:s3:::{BUCKET}/incoming/*"
    text = json.dumps(pol)
    assert "arn:aws:s3:::*" not in text and '"s3:*"' not in text and "PutObject" not in text


def test_receipt_rule_and_bucket_settings(inbound):
    assert inbound.receipt_rule() == {
        "Name": "joblens-alerts",
        "Enabled": True,
        "TlsPolicy": "Optional",
        "Recipients": ["alerts.joblens.club"],
        "ScanEnabled": True,
        "Actions": [{"S3Action": {"BucketName": BUCKET, "ObjectKeyPrefix": "incoming/"}}],
    }
    assert inbound.public_access_block() == {
        "BlockPublicAcls": True,
        "IgnorePublicAcls": True,
        "BlockPublicPolicy": True,
        "RestrictPublicBuckets": True,
    }
    (rule,) = inbound.lifecycle_config()["Rules"]
    assert rule["Status"] == "Enabled"
    assert rule["Filter"] == {"Prefix": "incoming/"}
    assert rule["Expiration"] == {"Days": 1}
    (enc,) = inbound.encryption_config()["Rules"]
    assert enc["ApplyServerSideEncryptionByDefault"] == {"SSEAlgorithm": "AES256"}
    assert inbound.ownership_controls() == {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]}


def test_private_key_is_read_without_pem_armour(inbound, key_files):
    key, _ = key_files
    assert inbound.read_private_key(key) == FAKE_KEY_BODY


def test_dkim_public_value_compare_ignores_dns_chunking(inbound):
    dns = '"v=DKIM1; k=rsa; p=MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQ" "KBgQfictionalPUBLIC"'
    assert inbound.dkim_p(dns) == inbound.dkim_p(TXT_VALUE)
    assert inbound.dkim_p('"v=DKIM1; p=other"') != inbound.dkim_p(TXT_VALUE)
    assert inbound.dkim_p("") == ""


# ---------------------------------------------------------------- --dry-run


def test_dry_run_on_fresh_account_plans_everything_in_order_and_only_reads(inbound, key_files, capsys):
    key, txt = key_files
    fake = FakeRunner(fresh_account())
    rc = inbound.main(["--dry-run", "--dkim-key", str(key), "--dkim-txt", str(txt)], runner=fake)
    out = capsys.readouterr().out
    assert rc == 0
    # only read-only AWS calls actually ran
    for op in fake.ops():
        assert op.split()[1].startswith(READ_ONLY_PREFIXES), op
    for cmd in fake.calls:
        assert cmd[:7] == ["aws", "--profile", "joblens", "--region", "ap-south-1", "--output", "json"]
    # the plan, in this order
    want = [
        "s3api create-bucket",
        "s3api put-public-access-block",
        "s3api put-bucket-ownership-controls",
        "s3api put-bucket-encryption",
        "s3api put-bucket-lifecycle-configuration",
        "s3api put-bucket-policy",
        "sesv2 create-email-identity",
        "ses create-receipt-rule-set",
        "ses create-receipt-rule",
        "ses set-active-receipt-rule-set",
    ]
    pos = [out.index(w) for w in want]
    assert pos == sorted(pos), out
    assert "LocationConstraint=ap-south-1" in out
    assert "--rule-set-name joblens-inbound" in out
    assert "<private key>" in out
    assert FAKE_KEY_BODY not in out and FAKE_KEY_BODY[:20] not in out
    assert "iam" not in " ".join(" ".join(c) for c in fake.calls)
    assert "put-role-policy" not in out and "put-user-policy" not in out


def test_dry_run_adds_the_rule_to_an_active_rule_set_and_never_switches_it(inbound, key_files, capsys):
    key, txt = key_files
    answers = fresh_account()
    answers["s3api head-bucket"] = ok("")
    answers["sesv2 get-email-identity"] = ok(
        {"DkimAttributes": {"SigningAttributesOrigin": "EXTERNAL", "Tokens": ["jl1"], "Status": "PENDING"}}
    )
    answers["ses describe-active-receipt-rule-set"] = ok(
        {
            "Metadata": {"Name": "other-project"},
            "Rules": [{"Name": "their-rule", "Recipients": ["x.example"]}],
        }
    )
    fake = FakeRunner(answers)
    rc = inbound.main(["--dry-run", "--dkim-key", str(key), "--dkim-txt", str(txt)], runner=fake)
    out = capsys.readouterr().out
    assert rc == 0
    assert "create-bucket" not in out
    assert "create-email-identity" not in out
    assert "ses create-receipt-rule --rule-set-name other-project" in out
    assert "create-receipt-rule-set" not in out
    assert "set-active-receipt-rule-set" not in out
    assert "update-receipt-rule" not in out


def test_dry_run_updates_a_drifted_rule_and_skips_an_identical_one(inbound, key_files, capsys):
    key, txt = key_files
    answers = fresh_account()
    answers["s3api head-bucket"] = ok("")
    drifted = dict(load().receipt_rule(), ScanEnabled=False)
    answers["ses describe-active-receipt-rule-set"] = ok(
        {"Metadata": {"Name": "joblens-inbound"}, "Rules": [drifted]}
    )
    fake = FakeRunner(answers)
    inbound.main(["--dry-run", "--dkim-key", str(key), "--dkim-txt", str(txt)], runner=fake)
    out = capsys.readouterr().out
    assert "ses update-receipt-rule --rule-set-name joblens-inbound" in out
    assert "set-active-receipt-rule-set" not in out

    answers["ses describe-active-receipt-rule-set"] = ok(
        {"Metadata": {"Name": "joblens-inbound"}, "Rules": [inbound.receipt_rule()]}
    )
    inbound.main(["--dry-run", "--dkim-key", str(key), "--dkim-txt", str(txt)], runner=FakeRunner(answers))
    out = capsys.readouterr().out
    assert "update-receipt-rule" not in out and "create-receipt-rule" not in out
    assert "receipt rule joblens-alerts: up to date" in out


def test_dry_run_switches_an_easy_dkim_identity_to_byodkim(inbound, key_files, capsys):
    key, txt = key_files
    answers = fresh_account()
    answers["sesv2 get-email-identity"] = ok(
        {"DkimAttributes": {"SigningAttributesOrigin": "AWS_SES", "Tokens": ["a", "b", "c"]}}
    )
    inbound.main(["--dry-run", "--dkim-key", str(key), "--dkim-txt", str(txt)], runner=FakeRunner(answers))
    out = capsys.readouterr().out
    assert "sesv2 put-email-identity-dkim-signing-attributes" in out
    assert "<private key>" in out and FAKE_KEY_BODY not in out


def test_head_bucket_forbidden_is_an_error_not_a_create(inbound, key_files, capsys):
    key, txt = key_files
    answers = fresh_account()
    answers["s3api head-bucket"] = err(
        "An error occurred (403) when calling the HeadBucket operation: Forbidden"
    )
    with pytest.raises(SystemExit) as e:
        inbound.main(
            ["--dry-run", "--dkim-key", str(key), "--dkim-txt", str(txt)], runner=FakeRunner(answers)
        )
    assert "403" in str(e.value)
    assert "create-bucket" not in capsys.readouterr().out


# ---------------------------------------------------------------- apply (fake runner)


def test_apply_passes_the_key_through_a_private_temp_file_that_is_deleted(inbound, key_files, capsys):
    key, txt = key_files
    fake = FakeRunner(fresh_account())
    rc = inbound.main(["--dkim-key", str(key), "--dkim-txt", str(txt)], runner=fake)
    out = capsys.readouterr().out
    assert rc == 0
    assert FAKE_KEY_BODY not in out
    (create,) = [c for c in fake.calls if "create-email-identity" in c]
    assert not any(FAKE_KEY_BODY in c for c in create)
    (ref,) = [c for c in create if c.startswith("file://")]
    path = ref[len("file://") :]
    mode, content = fake.files_seen[path]
    assert mode == 0o600
    assert json.loads(content) == {
        "EmailIdentity": "alerts.joblens.club",
        "DkimSigningAttributes": {"DomainSigningSelector": "jl1", "DomainSigningPrivateKey": FAKE_KEY_BODY},
    }
    assert not Path(path).exists()
    ops = fake.ops()
    assert ops.index("s3api put-bucket-policy") < ops.index("ses create-receipt-rule")
    assert ops[-1] == "ses set-active-receipt-rule-set"
    pol = [c for c in fake.calls if "put-bucket-policy" in c][0]
    assert json.loads(pol[pol.index("--policy") + 1]) == inbound.bucket_policy()


def test_aws_error_text_never_carries_the_key(inbound, key_files):
    key, txt = key_files
    answers = fresh_account()
    answers["sesv2 create-email-identity"] = err(f"bad value {FAKE_KEY_BODY}")
    with pytest.raises(SystemExit) as e:
        inbound.main(["--dkim-key", str(key), "--dkim-txt", str(txt)], runner=FakeRunner(answers))
    assert FAKE_KEY_BODY not in str(e.value)
    assert "<private key>" in str(e.value)


# ---------------------------------------------------------------- --check


def all_green() -> dict:
    mod = load()
    return {
        "s3api head-bucket": ok(""),
        "s3api get-public-access-block": ok({"PublicAccessBlockConfiguration": mod.public_access_block()}),
        "s3api get-bucket-ownership-controls": ok({"OwnershipControls": mod.ownership_controls()}),
        "s3api get-bucket-encryption": ok({"ServerSideEncryptionConfiguration": mod.encryption_config()}),
        "s3api get-bucket-lifecycle-configuration": ok(mod.lifecycle_config()),
        "s3api get-bucket-policy": ok({"Policy": json.dumps(mod.bucket_policy())}),
        "sesv2 get-email-identity": ok(
            {
                "VerifiedForSendingStatus": True,
                "DkimAttributes": {
                    "SigningEnabled": True,
                    "Status": "SUCCESS",
                    "Tokens": ["jl1"],
                    "SigningAttributesOrigin": "EXTERNAL",
                },
            }
        ),
        "ses describe-active-receipt-rule-set": ok(
            {"Metadata": {"Name": "joblens-inbound"}, "Rules": [mod.receipt_rule()]}
        ),
        "iam get-role-policy": ok(
            {
                "RoleName": "joblens-ec2-role",
                "PolicyName": "joblens-alerts-inbox",
                "PolicyDocument": mod.ec2_role_policy(),
            }
        ),
        "dig MX alerts.joblens.club": ok("10 inbound-smtp.ap-south-1.amazonaws.com.\n"),
        "dig TXT jl1._domainkey.alerts.joblens.club": ok(f'"v=DKIM1; k=rsa; {TXT_VALUE}"\n'),
    }


def run_check(inbound, key_files, answers):
    key, txt = key_files
    fake = FakeRunner(answers)
    rc = inbound.main(["--check", "--dkim-key", str(key), "--dkim-txt", str(txt)], runner=fake)
    return rc, fake


def test_check_all_green_exits_0_and_only_reads(inbound, key_files, capsys):
    rc, fake = run_check(inbound, key_files, all_green())
    out = capsys.readouterr().out
    assert rc == 0, out
    for op in fake.ops():
        assert op.split()[1].startswith(READ_ONLY_PREFIXES), op
    for name in (
        "bucket",
        "public block",
        "encryption",
        "lifecycle",
        "policy",
        "identity",
        "rule set",
        "mx",
        "dkim txt",
    ):
        assert any(line.startswith(name) and " ok " in line + " " for line in out.splitlines()), (name, out)
    assert "FAIL" not in out
    dig = [c for c in fake.calls if c[0] == "dig"]
    assert ["dig", "+short", "MX", "alerts.joblens.club", "@8.8.8.8"] in dig


def test_check_iam_access_denied_is_unknown_not_failure(inbound, key_files, capsys):
    answers = all_green()
    answers["iam get-role-policy"] = err(ACCESS_DENIED)
    rc, _ = run_check(inbound, key_files, answers)
    out = capsys.readouterr().out
    assert rc == 0
    assert any(line.startswith("ec2 role policy") and "unknown" in line for line in out.splitlines()), out


@pytest.mark.parametrize(
    "broken",
    [
        ("s3api head-bucket", err(NOT_FOUND_BUCKET)),
        ("dig MX alerts.joblens.club", ok("")),
        ("dig TXT jl1._domainkey.alerts.joblens.club", ok('"v=DKIM1; p=somethingelse"')),
        ("ses describe-active-receipt-rule-set", ok("")),
        ("s3api get-bucket-policy", ok({"Policy": json.dumps({"Version": "2012-10-17", "Statement": []})})),
        (
            "sesv2 get-email-identity",
            ok({"VerifiedForSendingStatus": False, "DkimAttributes": {"Status": "PENDING"}}),
        ),
        ("s3api get-bucket-lifecycle-configuration", err("NoSuchLifecycleConfiguration")),
    ],
)
def test_check_any_red_piece_exits_1(inbound, key_files, capsys, broken):
    answers = all_green()
    answers[broken[0]] = broken[1]
    rc, _ = run_check(inbound, key_files, answers)
    out = capsys.readouterr().out
    assert rc == 1, out
    assert "FAIL" in out


def test_check_accepts_policy_as_aws_returns_it(inbound, key_files, capsys):
    """AWS may hand back single-item lists as scalars and keys in another order."""
    answers = all_green()
    pol = inbound.bucket_policy()
    st = dict(pol["Statement"][0])
    st["Resource"] = [st["Resource"]]
    answers["s3api get-bucket-policy"] = ok(
        {"Policy": json.dumps({"Statement": [st], "Version": "2012-10-17"})}
    )
    rc, _ = run_check(inbound, key_files, answers)
    assert rc == 0, capsys.readouterr().out
