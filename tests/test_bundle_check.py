"""Bundle check tests: every check on temporary data directories."""

import gzip
import json

from gemini_work_bridge.bundle_check import CHECK_NAMES, check_bundle


def _write(base, rel, text):
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_check_bundle_harn_3390_job_003_shape(tmp_path):
    """TC1: the real job 003 shape passes every check."""
    data = tmp_path / "data"
    data.mkdir()
    for index in range(3):
        _write(data, f"db/table{index}.csv", "id\n1\n")
    for index in range(5):
        _write(data, f"prompts/prompt{index}.md", "# prompt\n")
    placeholder = '{"private_key_pem": "-----BEGIN RSA PRIVATE KEY-----..."}\n'
    names = []
    for index in range(97):
        name = f"w{index:02d}.jsonl"
        names.append(name)
        _write(data, f"transcripts/{name}", placeholder)
    _write(
        data,
        "transcripts_manifest.csv",
        "name\n" + "\n".join(names) + "\n",
    )

    prompt = "Write report.md and metrics.json for each transcript.\n"

    report = check_bundle(data, prompt, expected_outputs=["report.md", "metrics.json"])

    assert report.ok, report.to_dict()
    assert report.failures == []
    assert report.waived == []
    assert report.checks == {name: "pass" for name in CHECK_NAMES}


def test_check_bundle_unique_names(tmp_path):
    """TC2: two files sharing a basename fail with both paths listed."""
    data = tmp_path / "data"
    _write(data, "a/transcript.jsonl", "{}\n")
    _write(data, "b/Transcript.jsonl", "{}\n")

    report = check_bundle(data, "summarise")

    assert report.checks["unique-names"] == "fail"
    assert len(report.failures) == 1
    failure = report.failures[0]
    assert failure["check"] == "unique-names"
    assert failure["name"] == "transcript.jsonl"
    assert failure["files"] == [
        "data/a/transcript.jsonl",
        "data/b/Transcript.jsonl",
    ]


def test_check_bundle_manifest_scopes(tmp_path):
    """Manifest scope folders, name-column matching and the count fallback."""
    # no manifest -> pass
    no_manifest = tmp_path / "no-manifest"
    _write(no_manifest, "a.csv", "id\n1\n")
    assert check_bundle(no_manifest, "p").checks["manifest"] == "pass"

    # TC2: a short manifest and a name with no file -> missing and unlisted
    short = tmp_path / "short"
    for index in range(3):
        _write(short, f"transcripts/w{index}.jsonl", "{}\n")
    _write(
        short,
        "transcripts_manifest.csv",
        "name\nw0.jsonl\nw2.jsonl\nghost.jsonl\n",
    )
    report = check_bundle(short, "p")
    assert report.checks["manifest"] == "fail"
    failure = report.failures[0]
    assert failure["check"] == "manifest"
    assert failure["scope"] == "data/transcripts"
    assert failure["manifests"] == ["data/transcripts_manifest.csv"]
    assert failure["missing"] == ["ghost.jsonl"]
    assert failure["unlisted"] == ["data/transcripts/w1.jsonl"]

    # TC3: bare names, scope-relative and manifest-relative paths, a ./
    # prefix, backslashes and a different case all match the scope file
    forms = tmp_path / "forms"
    for name in ("a.jsonl", "b.jsonl", "c.jsonl", "d.jsonl", "E.jsonl"):
        _write(forms, f"transcripts/{name}", "{}\n")
    _write(
        forms,
        "transcripts_manifest.csv",
        "name\n"
        "a.jsonl\n"
        "transcripts/b.jsonl\n"
        "./transcripts/c.jsonl\n"
        "transcripts\\d.jsonl\n"
        "transcripts/e.jsonl\n",
    )
    assert check_bundle(forms, "p").checks["manifest"] == "pass"

    # TC4: a root manifest.csv scopes its own folder only; a sub-folder with no
    # manifest is not checked
    root = tmp_path / "root"
    _write(root, "a.csv", "id\n1\n")
    _write(root, "manifest.csv", "name\na.csv\n")
    _write(root, "sub/s1.csv", "id\n2\n")
    assert check_bundle(root, "p").checks["manifest"] == "pass"

    # TC5: two manifests in one folder with no stem folders union their names
    summed = tmp_path / "summed"
    _write(summed, "a.csv", "id\n1\n")
    _write(summed, "b.csv", "id\n2\n")
    _write(summed, "m1_manifest.csv", "name\na.csv\n")
    _write(summed, "m2_manifest.csv", "name\nb.csv\n")
    report = check_bundle(summed, "p")
    assert report.checks["manifest"] == "pass"
    assert report.failures == []

    # TC6: a self-listing manifest, blank records and blank name cells pass
    blanks = tmp_path / "blanks"
    _write(blanks, "a.csv", "id\n1\n")
    _write(
        blanks,
        "manifest.csv",
        "name\n,,,\n\nmanifest.csv\n a.csv \n,,\n",
    )
    assert check_bundle(blanks, "p").checks["manifest"] == "pass"

    # TC7: no name column -> row-count fallback against the scope file count
    counted = tmp_path / "counted"
    _write(counted, "a.csv", "id\n1\n")
    _write(counted, "b.csv", "id\n2\n")
    _write(counted, "manifest.csv", "id,size\n1,10\n2,20\n")
    assert check_bundle(counted, "p").checks["manifest"] == "pass"

    short_count = tmp_path / "short-count"
    _write(short_count, "a.csv", "id\n1\n")
    _write(short_count, "manifest.csv", "id,size\n1,10\n2,20\n")
    report = check_bundle(short_count, "p")
    assert report.checks["manifest"] == "fail"
    failure = report.failures[0]
    assert failure["rows"] == 2
    assert failure["files"] == 1
    assert failure["scope"] == "data"


def test_check_bundle_size(tmp_path):
    """TC4: a limit below the bundle size fails with size and limit."""
    data = tmp_path / "data"
    _write(data, "a.csv", "x" * 20)

    report = check_bundle(data, "p", size_limit=10)

    assert report.checks["size"] == "fail"
    failure = report.failures[0]
    assert failure["check"] == "size"
    assert failure["size"] == 20
    assert failure["limit"] == 10


def test_check_bundle_secrets(tmp_path):
    """TC5: one finding per secret kind, file and line only, never the match."""
    data = tmp_path / "data"
    github = "ghp_" + "A" * 36
    sk = "sk-" + "B" * 24
    aws_id = "AKIA" + "1234567890ABCDEF"
    aws_secret = "C" * 40
    key_header = "-----BEGIN RSA PRIVATE KEY-----"
    key_footer = "-----END RSA PRIVATE KEY-----"
    key_body = "MIIE" + "D" * 60
    json_body = "MIIE" + "E" * 60
    oauth = "release-token-value-12345678"
    secrets = [github, sk, aws_id, aws_secret, key_body, json_body, oauth]

    gz_path = data / "transcripts.jsonl.gz"
    data.mkdir()
    with gzip.open(gz_path, "wt", encoding="utf-8") as fh:
        fh.write("line one\n")
        fh.write("line two\n")
        fh.write(f"{github}\n")
    _write(data, "sk.txt", f"{sk}\n")
    _write(
        data,
        "aws.txt",
        f"# config\n{aws_id}\naws_secret_access_key = {aws_secret}\n",
    )
    # a real-looking PEM: a 64-character body line after the header
    _write(data, "key.pem", f"{key_header}\n{key_body}\n{key_footer}\n")
    # fewer than 64 base64 characters before another character: no finding
    _write(data, "short.pem", f"{key_header}\nMIIE\n{key_footer}\n")
    # a transcript quoting the header alone is a placeholder, not a key
    _write(
        data,
        "placeholder.jsonl",
        '{"private_key_pem": "-----BEGIN RSA PRIVATE KEY-----..."}\n',
    )
    # a JSON-escaped key on one line is a finding
    _write(
        data,
        "escaped.jsonl",
        f'{{"private_key_pem": "{key_header}\\n{json_body}"}}\n',
    )
    _write(data, "code.py", "refresh_token = creds.refresh_token\n")
    prompt = f'Grade it.\nplaceholder: "{key_header}..."\nrefresh_token = "{oauth}"\n'

    report = check_bundle(data, prompt)

    assert report.checks["secrets"] == "fail"
    found = {
        (failure["file"], failure["line"], failure["kind"])
        for failure in report.failures
    }
    assert found == {
        ("data/transcripts.jsonl.gz", 3, "github-token"),
        ("data/sk.txt", 1, "sk-key"),
        ("data/aws.txt", 2, "aws-access-key-id"),
        ("data/aws.txt", 3, "aws-secret-access-key"),
        ("data/key.pem", 1, "private-key"),
        ("data/escaped.jsonl", 1, "private-key"),
        ("prompt", 3, "oauth-refresh-token"),
    }
    serialized = json.dumps(report.to_dict())
    for secret in secrets:
        assert secret not in serialized
    # the placeholder and the short body are not findings
    assert all(
        failure["file"] != "data/placeholder.jsonl" for failure in report.failures
    )
    assert all(failure["file"] != "data/short.pem" for failure in report.failures)
    # the benign code assignment is not a finding
    assert all(failure["file"] != "data/code.py" for failure in report.failures)


def test_check_bundle_refresh_token_prefix_and_binary_skip(tmp_path):
    """A Google refresh-token prefix is found; a NUL binary file is skipped."""
    data = tmp_path / "data"
    data.mkdir()
    token = "1//" + "Ab1_-" * 6
    (data / "oauth.txt").write_text(f"x\n{token}\n")
    (data / "blob.bin").write_bytes(b"\x00\x00 ghp_" + b"A" * 36)

    report = check_bundle(data, "p")

    found = [
        (failure["file"], failure["line"], failure["kind"])
        for failure in report.failures
    ]
    assert found == [("data/oauth.txt", 2, "oauth-refresh-token")]
    assert token not in json.dumps(report.to_dict())


def test_check_bundle_outputs_named(tmp_path):
    """TC6: an expected output the prompt does not name is missing."""
    data = tmp_path / "data"
    _write(data, "a.csv", "id\n1\n")

    report = check_bundle(
        data,
        "Write report.md for the bundle.",
        expected_outputs=["report.md", "metrics.json"],
    )

    assert report.checks["outputs-named"] == "fail"
    failure = report.failures[0]
    assert failure["check"] == "outputs-named"
    assert failure["missing"] == ["metrics.json"]


def test_check_bundle_skip_waives_named_checks(tmp_path):
    """TC7: skip records a waiver and drops that check's failures."""
    data = tmp_path / "data"
    _write(data, "a/transcript.jsonl", "{}\n")
    _write(data, "b/Transcript.jsonl", "{}\n")
    _write(data, "token.txt", "ghp_" + "A" * 36 + "\n")

    both = check_bundle(data, "p")
    assert {failure["check"] for failure in both.failures} == {
        "unique-names",
        "secrets",
    }
    assert both.ok is False

    skipped = check_bundle(data, "p", skip=("secrets",))
    assert [failure["check"] for failure in skipped.failures] == ["unique-names"]
    assert skipped.checks["secrets"] == "waived"
    assert skipped.waived == ["secrets"]

    all_skipped = check_bundle(data, "p", skip=("secrets", "unique-names"))
    assert all_skipped.ok is True
    assert all_skipped.failures == []
    assert all_skipped.waived == ["secrets", "unique-names"]
