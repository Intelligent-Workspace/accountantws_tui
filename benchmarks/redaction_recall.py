"""How well does the text redaction catch planted personal data? (synthetic data only; seeded, so repeatable)

Run:  .venv/bin/python benchmarks/redaction_recall.py
Each case is (category, text, planted value). A case is CAUGHT when the planted value no longer appears in the redacted text.
Cases marked EXPECTED_MISS are shapes the rules deliberately cannot recognise; they are listed so the limits are visible.
"""
from __future__ import annotations

import random
from collections import defaultdict

from accountantws_tui.domain.redaction.categories import categories_for
from accountantws_tui.domain.redaction.detectors import DetectionContext, KnownPerson
from accountantws_tui.domain.redaction.text_engine import TextRedactor
from accountantws_tui.domain.redaction.tokens import TokenFactory

rng = random.Random(20240401)
FIRST = ["Maria", "James", "Priya", "Wei", "Olga", "Carlos", "Fatima", "Liam", "Aiko", "Noah", "Grace", "Tomas"]
LAST = ["Garcia", "Nguyen", "Patel", "Okafor", "Kowalski", "Haddad", "Larsen", "Moreau", "Tanaka", "Brennan", "Silva", "Novak"]
STREETS = ["Maple", "Oak Hill", "Cedar", "Lakeview", "Sunset", "Pine Ridge", "Washington", "Elm", "River", "Highland"]
SUFFIX = ["Street", "St", "Avenue", "Ave", "Road", "Rd", "Boulevard", "Blvd", "Drive", "Dr", "Lane", "Ln", "Court", "Ct", "Way"]
CITIES = ["Springfield", "Riverton", "Fairview", "Madison", "Georgetown", "Salem", "Franklin", "Clinton"]
STATES = ["IL", "CA", "TX", "NY", "FL", "WA", "OH", "GA"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
CLIENT = KnownPerson("Maria", "Garcia")


def digits(n): return "".join(str(rng.randint(0, 9)) for _ in range(n))
def ssn_parts():
    area = rng.choice([a for a in range(1, 900) if a != 666]); return f"{area:03d}", f"{rng.randint(1, 99):02d}", f"{rng.randint(1, 9999):04d}"
def phone_parts(): return str(rng.randint(2, 9)) + digits(2), str(rng.randint(2, 9)) + digits(2), digits(4)
def aba():
    while True:
        d = [rng.randint(0, 9) for _ in range(8)]
        check = (-(3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5]))) % 10
        return "".join(map(str, d + [check]))
def luhn_card():
    base = [4] + [rng.randint(0, 9) for _ in range(14)]
    total = sum((x * 2 - 9 if x * 2 > 9 else x * 2) if i % 2 == 0 else x for i, x in enumerate(reversed(base)))
    return "".join(map(str, base)) + str((10 - total % 10) % 10)
def name(): return rng.choice(FIRST), rng.choice(LAST)
def street(): return f"{rng.randint(1, 9999)} {rng.choice(STREETS)} {rng.choice(SUFFIX)}"
def date_parts(): return rng.randint(1, 12), rng.randint(1, 28), rng.randint(1940, 2005)


def cases():
    out = []  # (category, text, planted value, expected_miss)
    for _ in range(60):
        a, g, s = ssn_parts()
        for text, planted in ((f"SSN: {a}-{g}-{s}", f"{a}-{g}-{s}"), (f"Social Security Number {a} {g} {s}", f"{a} {g} {s}"),
                              (f"Taxpayer SSN\n{a}-{g}-{s}\nWages", f"{a}-{g}-{s}"), (f"SSN {a}{g}{s}", f"{a}{g}{s}"), (f"XXX-XX-{s}", f"XXX-XX-{s}")):
            out.append(("ssn", text, planted, False))
        out.append(("ssn", f"Reference {a}{g}{s} filed", f"{a}{g}{s}", True))      # bare 9 digits, no label: cannot be told from any number
    for _ in range(60):
        m, d, y = date_parts()
        for text, planted in ((f"Date of Birth: {m:02d}/{d:02d}/{y}", f"{m:02d}/{d:02d}/{y}"), (f"DOB {m}-{d}-{y}", f"{m}-{d}-{y}"),
                              (f"Born on {MONTHS[m-1]} {d}, {y}", f"{MONTHS[m-1]} {d}, {y}"), (f"Birthdate: {y}-{m:02d}-{d:02d}", f"{y}-{m:02d}-{d:02d}"),
                              (f"DOB:\n{m:02d}/{d:02d}/{y}", f"{m:02d}/{d:02d}/{y}")):
            out.append(("dob", text, planted, False))
        out.append(("dob", f"Dependent: Sam, {m:02d}/{d:02d}/{y}", f"{m:02d}/{d:02d}/{y}", True))   # a date with no birth label
    for _ in range(60):
        st, city, state, zip_ = street(), rng.choice(CITIES), rng.choice(STATES), digits(5)
        for text, planted in ((f"{st}, {city} {state} {zip_}", st), (f"{st}, {city}, {state} {zip_}", st), (f"{st.upper()}\n{city.upper()} {state} {zip_}", st.upper()),
                              (f"{st}, Apt {rng.randint(1, 40)}B", st), (f"PO Box {rng.randint(1, 9999)}", "PO Box"), (f"{city} {state} {zip_}", f"{state} {zip_}")):
            out.append(("address", text, planted, False))
        out.append(("address", f"Apt 5, {rng.randint(1, 99)} Rue de la Paix, Paris", "Rue de la Paix", True))  # non-US address
    for _ in range(60):
        r, acct, card = aba(), digits(rng.randint(8, 12)), luhn_card()
        for text, planted in ((f"Routing number {r}", r), (f"ABA/RTN: {r}", r), (f"Account number: {acct}", acct), (f"Acct # {acct}", acct),
                              (f"Card {card[:4]} {card[4:8]} {card[8:12]} {card[12:]}", card[:4] + " " + card[4:8]), (f"Card {card}", card)):
            out.append(("bank", text, planted, False))
        out.append(("bank", f"Deposit to {acct} at the usual bank", acct, True))    # account number with no label
    for _ in range(60):
        a, b, c = phone_parts()
        for text, planted in ((f"({a}) {b}-{c}", f"{b}-{c}"), (f"{a}-{b}-{c}", f"{b}-{c}"), (f"{a}.{b}.{c}", f"{b}.{c}"), (f"+1 {a} {b} {c}", f"{b} {c}")):
            out.append(("phone", f"Phone {text}", planted, False))
    for _ in range(60):
        f, l = name()
        email = f"{f.lower()}.{l.lower()}{rng.randint(1, 99)}@{rng.choice(['example.com', 'mail.example.org', 'corp.example.net'])}"
        out.append(("email", f"Contact {email} today", email, False))
    for _ in range(60):
        f, l = name()
        for text, planted in ((f"Taxpayer name: {f} {l}", f"{f} {l}"), (f"Spouse Name: {f} {l}", f"{f} {l}"), (f"Employee's name\n{f} {l}", f"{f} {l}"),
                              (f"Recipient's name: {f} {rng.choice('ABCDEFG')}. {l}", f"{f} "), (f"Dependent's name: {l.upper()} {f.upper()}", f"{l.upper()}")):
            out.append(("name (labelled)", text, planted, False))
        out.append(("name (unlabelled stranger)", f"Letter signed by {f} {l} on behalf of the firm", f"{f} {l}", True))
    for form in ("{c} {l}", "{l}, {c}", "{C} {L}", "Dear {c},", "{c} M. {l}"):
        for _ in range(12):
            out.append(("name (known client)", form.format(c="Maria", l="Garcia", C="MARIA", L="GARCIA") + " attended", "Garcia" if "Dear" not in form else "Maria", False))
    for _ in range(60):
        out.append(("government_id", f"Driver's license no. {rng.choice('ABCDEFG')}{digits(7)}", None, False))
        out.append(("pin", f"IP PIN: {digits(6)}", None, False))
        out.append(("health_id", f"Medicare ID {digits(3)}{rng.choice('ABCDEFG')}{digits(4)}", None, False))
    return out + messy_cases()


def messy_cases():
    """Real-world variants written WITHOUT looking at the rules: odd separators, punctuation, layouts."""
    out = []
    for _ in range(40):
        a, g, s = ssn_parts()
        for text, planted in ((f"SSN # {a} - {g} - {s}", f"{a} - {g} - {s}"), (f"SSN: {a}.{g}.{s}", f"{a}.{g}.{s}"), (f"SSN {a}\u2013{g}\u2013{s}", f"{a}\u2013{g}\u2013{s}"),
                              (f"Social Security No. (SSN): {a}-{g}-{s}", f"{a}-{g}-{s}"), (f"TIN: {a}-{g}-{s}", f"{a}-{g}-{s}"), (f"SSN\t{a}-{g}-{s}", f"{a}-{g}-{s}"),
                              (f"Employee's social security number\n{a}-{g}-{s}", f"{a}-{g}-{s}"), (f"Last 4 of SSN: {s}", s)):
            out.append(("ssn (messy)", text, planted, False))
        m, d, y = date_parts()
        for text, planted in ((f"Date of birth (MM/DD/YYYY): {m:02d}/{d:02d}/{y}", f"{m:02d}/{d:02d}/{y}"), (f"D.O.B. {m}/{d}/{str(y)[2:]}", f"{m}/{d}/{str(y)[2:]}"),
                              (f"Born: {d} {MONTHS[m-1][:3]} {y}", f"{d} {MONTHS[m-1][:3]} {y}"), (f"Date Born {m}/{d}/{y}", f"{m}/{d}/{y}"), (f"Birth date - {MONTHS[m-1]} {d}th, {y}", f"{MONTHS[m-1]} {d}th, {y}")):
            out.append(("dob (messy)", text, planted, False))
        n, st, city, state, zip_ = rng.randint(1, 999), rng.choice(STREETS), rng.choice(CITIES), rng.choice(STATES), digits(5)
        for text, planted in ((f"{n} N. {st} St. #{rng.randint(1, 20)}, {city}, {state} {zip_}", f"{n} N. {st}"), (f"{n} {st} Avenue NW, {city} {state} {zip_}-{digits(4)}", f"{n} {st} Avenue"),
                              (f"Suite 200, {n} {st} Ave, {city}, {state}", f"{n} {st} Ave"), (f"{n}-{n + 2} {st} St", f"{n}-{n + 2} {st}"), (f"{n} {st} Ave.\n{city}, {state} {zip_}", f"{n} {st} Ave")):
            out.append(("address (messy)", text, planted, False))
        r, acct = aba(), digits(rng.randint(8, 12))
        for text, planted in ((f"Bank routing (ABA) {r}", r), (f"Routing/Transit number: {r}", r), (f"Acct No. {acct[:2]}-{acct[2:7]}-{acct[7:]}", acct[2:7]), (f"Account #: {acct}", acct),
                              (f"Checking account number {acct}", acct), (f"Direct deposit account: {acct}", acct), (f"Account Number\n{acct}", acct)):
            out.append(("bank (messy)", text, planted, False))
        a1, b1, c1 = phone_parts()
        for text, planted in ((f"Tel: {a1}/{b1}-{c1}", f"{b1}-{c1}"), (f"Mobile ({a1})-{b1}-{c1}", f"{b1}-{c1}"), (f"Phone: 1-{a1}-{b1}-{c1} ext 12", f"{b1}-{c1}"), (f"Cell {a1} {b1} {c1}", f"{b1} {c1}")):
            out.append(("phone (messy)", text, planted, False))
        f, l = name()
        for text, planted in ((f"Name of taxpayer: {f} {l}", l), (f"Primary taxpayer\n{f} {l}", l), (f"Taxpayer's First Name {f} Last Name {l}", l), (f"Preparer note: spouse {f} {l} moved", l)):
            out.append(("name (messy labelled)", text, planted, text.startswith("Preparer note")))
    return out


DECOYS = [
    "Wages, tips, other compensation 52,000.00", "Federal income tax withheld 7,812.55", "Form 1040 U.S. Individual Income Tax Return 2024", "Schedule C Profit or Loss From Business",
    "Total payments 12,345.67 Refund 1,204.00", "Box 12a code DD 8,431.20", "Tax year beginning 01/01/2024 and ending 12/31/2024", "Due date April 15, 2025",
    "See instructions on page 12 for line 9", "Invoice 2024-0042 dated 03/04/2025", "Standard deduction 14,600", "Qualified business income deduction 3,402",
    "Mileage 12,480 miles at 0.67 per mile", "Depreciation and section 179 expense deduction 5,000", "Form W-2 Wage and Tax Statement Copy B", "Department of the Treasury Internal Revenue Service",
    "Capital gain distributions 1,250.00 short term 880.10", "Medical and dental expenses 4,321.99", "Rental real estate royalties partnerships 18,900", "Page 3 of 14 Form 8949",
    "Line 1a total amount from Form(s) W-2 box 1 52000", "Adjusted gross income 61,882", "Estimated tax payment 1,500 quarter 2", "Number of dependents 2", "Schedule 1 additional income 750",
]


def main() -> None:
    engine = TextRedactor(categories_for(False), DetectionContext((CLIENT,)), TokenFactory(b"bench" * 8))
    stats = defaultdict(lambda: [0, 0, 0, 0])   # caught, missed, expected-miss caught, expected-miss missed
    misses = defaultdict(list)
    for category, text, planted, expected_miss in cases():
        out, _ = engine.replace(text)
        caught = (planted not in out) if planted else (out != text)
        column = (2 if caught else 3) if expected_miss else (0 if caught else 1)
        stats[category][column] += 1
        if column == 1 and len(misses[category]) < 4:
            misses[category].append(text.replace("\n", " / "))
    print(f"{'category':32} {'cases':>6} {'caught':>7} {'recall':>7}   hard cases the rules cannot see (caught/total)")
    total_ok = total = 0
    for category in sorted(stats):
        caught, missed, hard_caught, hard_missed = stats[category]
        n = caught + missed
        total_ok, total = total_ok + caught, total + n
        hard = f"{hard_caught}/{hard_caught + hard_missed}" if hard_caught + hard_missed else "-"
        print(f"{category:32} {n:>6} {caught:>7} {(f'{caught / n:.1%}' if n else '-'):>7}   {hard}")
    print(f"{'ALL (excluding hard cases)':32} {total:>6} {total_ok:>7} {total_ok / total:>7.1%}")
    if "-v" in __import__("sys").argv:
        print("\nSample misses (first 4 per category):")
        for category, texts in sorted(misses.items()):
            for text in texts:
                print(f"   {category}: {text!r}")
    false_positives = [(text, [f.value for f in engine.find(text)]) for text in DECOYS if engine.find(text)]
    print(f"\nFalse positives on {len(DECOYS)} ordinary tax lines: {len(false_positives)}")
    for text, found in false_positives:
        print(f"   {text!r} -> {found}")


if __name__ == "__main__":
    main()
