"""src/study/access.py and the dev command that makes links (decision 0024)."""

import re
from urllib.parse import parse_qs, urlsplit

import pytest

from src.api import dev
from src.interaction import store
from src.study import access
from src.understanding import store as participant_files


@pytest.fixture
def conn(tmp_path, frozen):
    participant_files.create_participant("p_lin", "America/New_York", tmp_path)
    c = store.open_participant("p_lin", tmp_path)
    yield c
    c.close()


def test_only_the_hash_is_stored(conn, tmp_path):
    token = access.issue(conn, "p_lin")
    assert len(token) >= 43                                       # 32 random bytes
    rows = conn.execute("SELECT * FROM access_token").fetchall()
    assert len(rows) == 1 and token not in str(tuple(rows[0]))
    assert token.encode() not in (tmp_path / "p_lin.sqlite").read_bytes()
    assert access.check("p_lin", token, tmp_path)


def test_check_refuses_everything_else(conn, tmp_path):
    token = access.issue(conn, "p_lin")
    for pid, t in [("p_lin", None), ("p_lin", ""), ("p_lin", token[:-1]), ("p_nobody", token),
                   ("../p_lin", token), ("p_lin", token + " ")]:
        assert not access.check(pid, t, tmp_path)


def test_check_refuses_a_participant_with_no_token_yet(conn, tmp_path):
    assert not access.check("p_lin", "anything", tmp_path)


def test_rotating_replaces_the_token(conn, tmp_path):
    old = access.issue(conn, "p_lin")
    new = access.issue(conn, "p_lin")
    assert old != new and not access.check("p_lin", old, tmp_path) and access.check("p_lin", new, tmp_path)
    assert conn.execute("SELECT count(*) FROM access_token").fetchone()[0] == 1


@pytest.mark.parametrize("header,expected", [
    ("Bearer abc", "abc"), ("bearer abc", "abc"), ("Bearer  abc ", "abc"), ("Bearer", None), ("Bearer ", None),
    ("Basic abc", None), ("abc", None), (None, None), ("", None)])
def test_bearer_header(header, expected):
    assert access.bearer(header) == expected


def test_the_link_keeps_the_token_in_the_fragment(monkeypatch):
    monkeypatch.setenv("MIRROR_PUBLIC_URL", "https://mirror.example/")
    link = access.personal_link("p_lin", "tok-en_1")
    parts = urlsplit(link)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "mirror.example", "/")
    assert parse_qs(parts.query) == {"p": ["p_lin"]} and parts.fragment == "t=tok-en_1"


def test_dev_create_and_rotate_print_working_links(tmp_path, frozen, monkeypatch, capsys):
    monkeypatch.setenv("MIRROR_DATA_DIR", str(tmp_path))
    dev.main(["create", "p_try", "--tz", "America/New_York"])
    first = re.search(r"#t=(\S+)", capsys.readouterr().out).group(1)
    assert access.check("p_try", first, tmp_path)
    with pytest.raises(SystemExit):
        dev.main(["token", "p_try"])                              # --rotate is required
    dev.main(["token", "p_try", "--rotate"])
    second = re.search(r"#t=(\S+)", capsys.readouterr().out).group(1)
    assert access.check("p_try", second, tmp_path) and not access.check("p_try", first, tmp_path)


@pytest.mark.parametrize("url,warns", [
    ("https://mirror.example.ts.net/?p=a#t=b", False),
    ("http://127.0.0.1:8000/?p=a#t=b", False),
    ("http://localhost:8000/?p=a#t=b", False),
    ("http://[::1]:8000/?p=a#t=b", False),
    ("http://192.168.1.20:8000/?p=a#t=b", True),
    ("http://mirror.example/?p=a#t=b", True),
])
def test_a_link_that_isnt_https_or_local_is_warned_about(url, warns):
    assert (access.insecure_link_warning(url) is not None) is warns


@pytest.mark.parametrize("public_url,warns", [("http://mirror.example", True), ("https://mirror.example", False),
                                              (None, False)])        # None: the localhost default
def test_dev_create_and_rotate_warn_on_a_plain_http_link(tmp_path, frozen, monkeypatch, capsys, public_url, warns):
    monkeypatch.setenv("MIRROR_DATA_DIR", str(tmp_path))
    if public_url:
        monkeypatch.setenv("MIRROR_PUBLIC_URL", public_url)
    else:
        monkeypatch.delenv("MIRROR_PUBLIC_URL", raising=False)
    dev.main(["create", "p_try", "--tz", "America/New_York"])
    err = capsys.readouterr().err
    assert ("WARNING: this link is not https" in err) is warns
    dev.main(["token", "p_try", "--rotate"])
    assert ("WARNING" in capsys.readouterr().err) is warns
