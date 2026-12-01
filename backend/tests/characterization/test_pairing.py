"""Characterization (EPIC-01). Pins behaviour that must survive simplification. Allowed to change only by EPIC-03
(one aircraft type and retrain) or EPIC-08 (λ/scoring) with old→new values recorded in the epic report.

Pairing primitives (decision D16 keeps them): code format, normalise, hash/verify round-trip, session tokens, the rate
limit, and the QR URL format. From service this imports only aerolink.service.pairing and
aerolink.service.devices.pairing_url.
"""

import re

from aerolink.service import pairing
from aerolink.service.devices import pairing_url

URL = "https://aerolink.example/device/ac-7?code=K7QF2XM4TB"


def test_code_format_is_ten_base32_characters():
    for _ in range(20):
        code = pairing.new_code()
        assert len(code) == pairing.CODE_LENGTH == 10
        assert re.fullmatch(r"[A-Z2-7]{10}", code)


def test_codes_are_random():
    assert len({pairing.new_code() for _ in range(50)}) == 50


def test_normalise_forgives_case_spaces_and_dashes():
    assert pairing.normalise(" k7qf-2xm4 tb ") == "K7QF2XM4TB"


def test_hash_and_verify_round_trip():
    code = pairing.new_code()
    stored, salt = pairing.make_hash(code)
    assert re.fullmatch(r"[0-9a-f]{64}", stored) and re.fullmatch(r"[0-9a-f]{32}", salt)
    assert pairing.verify(code, stored, salt)
    assert pairing.verify(code.lower(), stored, salt)  # typed by hand
    assert pairing.verify(f"{code[:5]}-{code[5:]}", stored, salt)
    wrong = "AAAAAAAAAA" if code != "AAAAAAAAAA" else "BBBBBBBBBB"
    assert not pairing.verify(wrong, stored, salt)


def test_same_code_gets_a_different_salt_each_time():
    code = pairing.new_code()
    (h1, s1), (h2, s2) = pairing.make_hash(code), pairing.make_hash(code)
    assert s1 != s2 and h1 != h2


def test_session_token_and_its_sha256():
    t1, t2 = pairing.new_token(), pairing.new_token()
    assert t1 != t2 and len(t1) >= 43
    digest = pairing.token_hash(t1)
    assert re.fullmatch(r"[0-9a-f]{64}", digest)
    assert digest == pairing.token_hash(t1) and digest != pairing.token_hash(t2)


def test_rate_limit_blocks_after_five_failures_and_recovers():
    now = [0.0]
    limiter = pairing.RateLimiter(clock=lambda: now[0])
    for _ in range(pairing.MAX_FAILURES - 1):
        limiter.fail("ac-1")
    assert not limiter.blocked("ac-1")
    limiter.fail("ac-1")
    assert limiter.blocked("ac-1")
    assert not limiter.blocked("ac-2")  # per device
    now[0] += pairing.FAILURE_WINDOW_S + 1
    assert not limiter.blocked("ac-1")  # the window has passed
    limiter.fail("ac-1")
    limiter.reset("ac-1")
    assert not limiter.blocked("ac-1")


def test_qr_url_format():
    assert pairing_url("https://aerolink.example", "ac-7", "K7QF2XM4TB") == URL
    assert pairing_url("aerolink.example/", "ac-7", "K7QF2XM4TB") == URL
