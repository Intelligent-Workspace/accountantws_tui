import sys

import pytest

from accountantws_tui.domain.redaction.categories import DEFAULT_CATEGORIES, Category, categories_for
from accountantws_tui.domain.redaction.detectors import DetectionContext, KnownPerson
from accountantws_tui.domain.redaction.detectors.financial import aba_checksum_ok, iban_ok, luhn_ok
from accountantws_tui.domain.redaction.findings import Finding, resolve_overlaps
from accountantws_tui.domain.redaction.text_engine import TextRedactor
from accountantws_tui.domain.redaction.tokens import KEY_ENV, KeyStore, TokenFactory

KEY = b"k" * 32
ANN = DetectionContext((KnownPerson("Ann", "Lee"),))


def engine(categories=DEFAULT_CATEGORIES, context=ANN, key=KEY):
    return TextRedactor(frozenset(categories), context, TokenFactory(key))


def cats(text, **kw):
    return sorted(f.category.value for f in engine(**kw).find(text))


# ------------------------------------------------------------------ categories one by one
@pytest.mark.parametrize("text,category", [
    ("SSN 123-45-6789", "ssn"), ("123 45 6789", "ssn"), ("Social Security Number: 123456789", "ssn"), ("XXX-XX-6789", "ssn"),
    ("ITIN 912-70-1234", "ssn"),
    ("Date of Birth: 04/12/1985", "dob"), ("DOB 1985-04-12", "dob"), ("born on March 3, 1990", "dob"), ("Birthdate: 3 March 1990", "dob"),
    ("1234 Maple Street, Apt 5B", "address"), ("77 N. Oak Ave", "address"), ("PO Box 4521", "address"), ("Springfield IL 62704", "address"),
    ("Routing number 021000021", "bank"), ("Account number: 4400123456", "bank"), ("acct # 000123456789", "bank"),
    ("Card 4111 1111 1111 1111", "bank"), ("GB82 WEST 1234 5698 7654 32", "bank"),
    ("(415) 555-0132", "phone"), ("415.555.0132", "phone"), ("+1 415 555 0132", "phone"),
    ("ann@example.com", "email"), ("IP PIN: 123456", "pin"), ("Driver's license no. D1234567", "government_id"), ("Passport 123456789A", "government_id"),
    ("Medicare ID 1EG4TE5MK73", "health_id"),
])
def test_detects_each_category(text, category):
    assert category in cats(text), text


def test_known_person_in_every_written_form():
    for text in ("Ann Lee", "ANN LEE", "Ann M. Lee", "Lee, Ann", "Dear Ann,", "Mr. Lee"):
        assert cats(text) == ["name"], text


def test_labelled_names_are_found_and_labels_are_kept():
    out, found = engine().replace("Spouse Name: Robert Smith   SSN: 123-45-6789")
    assert out.startswith("Spouse Name: [NAME-") and "Robert" not in out and "SSN: [SSN-" in out


def test_spouse_sharing_the_surname_is_redacted_completely_and_gets_a_different_token():
    out = engine().replace("Taxpayer name: Ann Lee\nSpouse Name: Robert Lee")[0]
    assert "Robert" not in out and "Lee" not in out
    first, second = [line.split(": ")[1] for line in out.splitlines()]
    assert first != second


# ------------------------------------------------------------------ things that must NOT be redacted
@pytest.mark.parametrize("text", [
    "Wages 52,000.00", "Box 1 Wages, tips, other compensation 48210.55", "Total tax 12,345", "Form 1040 Tax Year 2024",
    "Invoice 2024-0042", "Page 3 of 12", "Date 04/12/2025", "See line 9 on Schedule C", "ZIP is nice", "123-45-0000", "000-12-3456",
])
def test_ordinary_tax_text_is_left_alone(text):
    assert cats(text) == [], text


def test_ein_is_off_by_default_and_on_when_asked():
    assert "ein" not in cats("EIN 12-3456789")
    assert cats("EIN 12-3456789", categories=categories_for(True)) == ["ein"]
    assert cats("Code 07-1234567", categories=categories_for(True)) == []  # 07 is not a valid EIN prefix


def test_checksums():
    assert aba_checksum_ok("021000021") and not aba_checksum_ok("021000022")
    assert luhn_ok("4111111111111111") and not luhn_ok("4111111111111112")
    assert iban_ok("GB82 WEST 1234 5698 7654 32") and not iban_ok("GB82 WEST 1234 5698 7654 33")
    assert cats("Routing number 021000022") == []  # bad checksum: not a routing number


# ------------------------------------------------------------------ tokens
def test_same_value_same_token_across_texts_and_formats():
    a = engine().replace("SSN 123-45-6789")[0]
    b = engine().replace("Social security number: 123456789")[0]
    assert a.split()[-1] == b.split()[-1]


def test_token_depends_on_key_and_category_and_never_contains_the_value():
    one = engine(key=b"a" * 32).replace("SSN 123-45-6789")[0]
    two = engine(key=b"b" * 32).replace("SSN 123-45-6789")[0]
    assert one != two and "6789" not in one and "123" not in one


def test_output_is_deterministic():
    text = "Taxpayer name: Ann Lee SSN 123-45-6789 DOB 04/12/1985 1234 Maple Street, Springfield IL 62704"
    assert engine().replace(text) == engine().replace(text)


def test_filenames_are_redacted_with_filesystem_safe_tokens():
    name = engine().redact_filename("Ann Lee SSN 123-45-6789 W2.pdf")
    assert "Ann" not in name and "6789" not in name and "[" not in name and name.endswith("W2.pdf")


# ------------------------------------------------------------------ overlaps and keys
def test_overlapping_findings_merge_into_one():
    merged = resolve_overlaps([Finding(Category.PHONE, 0, 10, "a"), Finding(Category.BANK, 5, 20, "b"), Finding(Category.EMAIL, 30, 40, "c")])
    assert [(f.start, f.end) for f in merged] == [(0, 20), (30, 40)]


def test_key_store_creates_private_file_once_and_env_overrides(tmp_path):
    store = KeyStore(tmp_path / "sub" / "k", env={})
    first = store.load_or_create()
    assert store.load_or_create() == first
    if sys.platform != "win32":   # Windows has no permission bits (the key file is restricted with an access list there)
        assert (tmp_path / "sub" / "k").stat().st_mode & 0o777 == 0o600
    assert KeyStore(tmp_path / "x", env={KEY_ENV: "secret"}).load_or_create() == b"secret"


def test_an_address_never_swallows_a_neighbouring_line():
    text = "SSN: 123-45-6789\n1234 Maple Street\nDOB: 04/12/1985"
    assert cats(text) == ["address", "dob", "ssn"]
    assert cats("123-45-6789 1234 Maple Street") == ["address", "ssn"]


@pytest.mark.parametrize("text,category", [
    ("SSN # 123 - 45 - 6789", "ssn"), ("SSN: 123.45.6789", "ssn"), ("SSN 123–45–6789", "ssn"), ("Last 4 of SSN: 6789", "ssn"),
    ("Date of birth (MM/DD/YYYY): 04/12/1985", "dob"), ("D.O.B. 4/12/85", "dob"), ("Date Born 04/12/1985", "dob"),
    ("Bank routing (ABA) 021000021", "bank"), ("Routing/Transit number: 021000021", "bank"),
    ("Tel: 415/555-0132", "phone"), ("Taxpayer's First Name Carlos Last Name Silva", "name"),
])
def test_real_world_variants_found_by_the_benchmark(text, category):
    assert category in cats(text), text


def test_variants_do_not_cause_false_positives():
    for text in ("Version 1.2.3", "IP 192.168.1.1", "Total 1234.56.7890", "Amount 123.45", "Pages 123 - 45 of 6789 total", "Routing slip 123456789 attached"):
        assert "ssn" not in cats(text), text
    assert "bank" in cats("Routing slip 021000021 attached")   # a checksum-valid number right after "routing": redacted, the cautious choice


def test_a_token_can_never_be_mistaken_for_personal_data_whatever_the_key():
    """Tokens are re-read by OCR when a file is verified. A token that looked like a PIN or a number would make good output fail."""
    import os
    for _ in range(300):
        factory = TokenFactory(os.urandom(32))
        redactor = TextRedactor(frozenset(Category), ANN, factory)
        for category in Category:
            token = factory.token_for(category.value, "some value")
            assert not any(c.isdigit() for c in token), token
            assert redactor.find(f"Employee name: {token}   SSN: {token}  ID {token}") == [], token
