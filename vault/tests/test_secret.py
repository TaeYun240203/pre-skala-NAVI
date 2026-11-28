import pytest
from conftest import TEST_KEY

from app.secret import check_seed, seal, totp_code, unseal

_SCOPE = ("u_1", "login", "https://portal.korea.ac.kr")
_VALUES = {"username": "id-0001", "password": "pw-0001"}


def test_t1_seal_round_trip():
    encrypted = seal(TEST_KEY, *_SCOPE, _VALUES)
    assert unseal(TEST_KEY, *_SCOPE, encrypted) == _VALUES


@pytest.mark.parametrize(
    "index, replacement", ((0, "u_2"), (1, "card"), (2, "https://a.com"))
)
def test_t2_other_scope_rejected(index, replacement):
    encrypted = seal(TEST_KEY, *_SCOPE, _VALUES)
    scope = list(_SCOPE)
    scope[index] = replacement
    with pytest.raises(ValueError):
        unseal(TEST_KEY, *scope, encrypted)


def test_t3_modified_ciphertext_rejected():
    encrypted = bytearray(seal(TEST_KEY, *_SCOPE, _VALUES))
    encrypted[19] ^= 1
    with pytest.raises(ValueError):
        unseal(TEST_KEY, *_SCOPE, bytes(encrypted))


def test_t6_rfc_totp_and_padding():
    seed = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    for timestamp, expected in (
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
    ):
        assert totp_code(seed, timestamp) == expected
    short_seed = "JBSWY3DPEHPK3PXP"
    assert totp_code(short_seed, 59) == totp_code(short_seed + "====", 59)


def test_t7_accepted_seeds_generate_codes():
    accepted = ["JBSWY3DPEHPK3PXP", "JBSWY3DPEHPK3PXP====", "A" * 256 + "===="]
    for seed in accepted:
        assert check_seed(seed), seed
        code = totp_code(seed, 59)
        assert len(code) == 6 and code.isascii() and code.isdecimal(), seed


@pytest.mark.parametrize(
    "seed",
    (
        "A" * 257,
        "jbswy3dpehpk3pxp",
        "AA AA",
        "A1",
        "A8",
        "A0",
        "",
        "A",
        "ABC",
        "ABCDEF",
    ),
)
def test_t7_rejected_seeds(seed):
    assert not check_seed(seed)
