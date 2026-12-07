from enterprise_platform.simulator.fake_pii import (
    AADHAAR_PATTERN,
    FAKE_AADHAAR_PREFIX,
    FAKE_PAN_PREFIX,
    FAKE_PHONE_PREFIX,
    PAN_PATTERN,
    PHONE_PATTERN,
    FakePII,
)


def test_pan_format_and_fake_prefix():
    generator = FakePII(seed=42)

    for _ in range(1000):
        pan = generator.pan()
        assert PAN_PATTERN.fullmatch(pan), pan
        assert pan.startswith(FAKE_PAN_PREFIX), pan


def test_aadhaar_format_and_fake_prefix():
    generator = FakePII(seed=42)

    for _ in range(1000):
        aadhaar = generator.aadhaar()
        assert AADHAAR_PATTERN.fullmatch(aadhaar), aadhaar
        assert aadhaar.startswith(FAKE_AADHAAR_PREFIX), aadhaar


def test_phone_format_and_fake_prefix():
    generator = FakePII(seed=42)

    for _ in range(1000):
        phone = generator.phone()
        assert PHONE_PATTERN.fullmatch(phone), phone
        assert phone.startswith(FAKE_PHONE_PREFIX), phone


def test_same_seed_gives_same_values():
    a = FakePII(seed=7)
    b = FakePII(seed=7)
    c = FakePII(seed=8)

    pans_a = [a.pan() for _ in range(5)]
    pans_b = [b.pan() for _ in range(5)]
    pans_c = [c.pan() for _ in range(5)]

    assert pans_a == pans_b
    assert pans_a != pans_c


def test_values_never_repeat():
    generator = FakePII(seed=3)
    pans = [generator.pan() for _ in range(20_000)]

    assert len(set(pans)) == len(pans)
