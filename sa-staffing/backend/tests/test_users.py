import pytest

from app.users import hash_password, norm_email, norm_phone, verify_password


@pytest.mark.parametrize("raw", ["806.555.0101", "(806) 555-0101", "806 555 0101", "8065550101"])
def test_norm_phone_keeps_10_digits(raw):
    assert norm_phone(raw) == "8065550101"


@pytest.mark.parametrize("raw", ["555-0101", "", "+1 806 555 0101", "18065550101"])
def test_norm_phone_refuses_bad(raw):
    with pytest.raises(ValueError):
        norm_phone(raw)


def test_norm_email():
    assert norm_email("  Maria@TTU.edu ") == "maria@ttu.edu"


def test_password_round_trip():
    h = hash_password("correct horse")
    assert verify_password("correct horse", h) and not verify_password("wrong", h)
