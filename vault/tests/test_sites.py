import pytest

from app.sites import SiteError, check_site, matches, to_origin


def test_t4_valid_sites():
    for site in (
        "https://portal.korea.ac.kr",
        "https://a.com:8443",
        "https://a.com:443",
        "https://A.com",
    ):
        assert check_site(site), site


@pytest.mark.parametrize(
    "site",
    (
        "http://a.com",
        "https://a.com/",
        "https://a.com/login",
        "https://a.com?x=1",
        "https://a.com#x",
        "https://",
        "a.com",
        "https://" + "a" * 248,
        "https://*.a.com",
        "https://a b.com",
        "https://u@a.com",
        "https://a.com:0",
        "https://a.com:x",
        "https://[::1]",
        "https://a.com:",
        "HTTPS://a.com",
        "https://a.com ",
    ),
)
def test_t4_invalid_sites(site):
    assert not check_site(site)


def test_t4_origin_conversion():
    for value, expected in (
        ("portal.korea.ac.kr", "https://portal.korea.ac.kr"),
        ("HTTPS://Portal.Korea.ac.kr/login?x=1", "https://portal.korea.ac.kr"),
        ("https://a.com:443", "https://a.com"),
        ("http://127.0.0.1:8090/a", "http://127.0.0.1:8090"),
        ("https://u@a.com", "https://a.com"),
    ):
        assert to_origin(value, True) == expected


@pytest.mark.parametrize(
    "value, add_scheme",
    (
        ("", True),
        ("*.a.com", True),
        ("android://x@com.a", True),
        ("ftp://a.com", True),
        ("https://a.com:0", True),
        ("https://a.com:70000", True),
        ("https://a\t.com", True),
        ("a.com", False),
    ),
)
def test_t4_invalid_origins(value, add_scheme):
    with pytest.raises(SiteError):
        to_origin(value, add_scheme)


def test_t5_site_matching():
    for site, accepted, rejected in (
        (
            "https://a.com",
            ("https://a.com", "https://A.com", "https://a.com:8443"),
            ("http://a.com", "https://www.a.com"),
        ),
        (
            "https://a.com:8443",
            ("https://a.com:8443",),
            ("https://a.com", "https://a.com:9443"),
        ),
        (
            "https://a.com:443",
            ("https://a.com", "https://a.com:443", "https://a.com:8443"),
            ("http://a.com", "https://www.a.com"),
        ),
        ("https://a.com.", ("https://a.com",), ()),
        ("https://한국.kr", ("https://xn--3e0b707e.kr",), ()),
    ):
        for origin in accepted:
            assert matches(site, to_origin(origin, False)), (site, origin)
        for origin in rejected:
            assert not matches(site, to_origin(origin, False)), (site, origin)
    for site in ("https://a\\b.com", "https://a%2Eb.com", "https://a\x01.com"):
        assert check_site(site), site
        assert not matches(site, to_origin(site, False)), site
