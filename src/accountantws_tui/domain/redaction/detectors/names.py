"""Names. Rules cannot recognise an arbitrary name, so we match (1) people we KNOW by name, exactly,
and (2) names written next to a label such as "Taxpayer name:". An unlabelled stranger's name is not found."""
from __future__ import annotations

import re

from ..categories import Category
from ..findings import Finding
from .base import KnownPerson

_LABEL = (r"(?i:\b(?:(?:employee|taxpayer|spouse|recipient|payee|payer|participant|beneficiary|student|dependent|owner|primary|secondary|account\s+holder)'?s?\s+"
          r"(?:first\s+|last\s+|full\s+)?name(?:\s+and\s+initial)?|(?:first|last|full|legal)\s+name|name\s+of\s+(?:taxpayer|recipient|employee|payee|spouse)|"
          r"taxpayer|spouse|recipient|payee|name)\b)")
_CANDIDATE = re.compile(rf"{_LABEL}[\s:.,#-]{{0,6}}((?:[A-Z][A-Za-z'’-]*\.?)(?:[ \t]+[A-Z][A-Za-z'’-]*\.?){{1,3}})")
# "... enter their name (attach statement if required): Sam Lee" : a label that mentions a name, a colon, then the name ending the line
_AFTER_COLON = re.compile(r"(?i:\bname\b)[^\n:]{0,70}:[ \t]*((?:[A-Z][A-Za-z'’.-]*)(?:[ \t]+[A-Z][A-Za-z'’.-]*){1,3})[ \t]*$", re.M)
_SINGLE = re.compile(r"(?i:\b(?:first|last|given|family|middle)\s+name\b)[\s:.,#-]{0,6}([A-Z][A-Za-z'’-]+)")
_FORM_WORDS = {w.casefold() for w in (
    "Address", "Number", "No", "Account", "Social", "Security", "Date", "Birth", "Phone", "Email", "City", "State", "Zip", "Code", "Street", "Box", "Wages", "Tax",
    "Income", "Federal", "State", "Employer", "Identification", "Form", "Name", "Filing", "Status", "Single", "Married", "Joint", "Head", "Household", "Return", "Total",
    "Amount", "Box", "Copy", "Ssn", "Dob", "Ein", "Itin", "Tin", "Fein", "Ip", "Pin", "Id", "Dl", "Medicare", "Medicaid", "Routing", "Aba", "License", "Licence", "Passport", "Email", "Telephone", "Tel", "Mobile", "Cell", "Department", "Treasury", "Internal", "Revenue", "Service", "Statement", "And", "Of", "The", "For", "Initial", "Suffix", "Last", "First",
    "Employee", "Taxpayer", "Spouse", "Dependent", "Payer", "Payee", "Recipient", "Inc", "Llc", "Corp", "Company")}
_FORM_WORDS |= {w.casefold() for w in (
    "Your", "You", "Yours", "Spouse", "If", "Relationship", "Enter", "Check", "See", "Home", "Foreign", "Town", "Apt", "Province", "County", "Postal",
    "Presidential", "Election", "Campaign", "Dependents", "Child", "Qualifying", "Occupation", "Daytime", "Signature", "Sign", "Here", "Joint", "Only",
    "Paid", "Preparer", "Firm", "Self", "Other", "Digital", "Assets", "Standard", "Deduction", "Someone", "Can", "Claim", "Filing", "Separately",
    "Surviving", "Household", "Nonresident", "Alien", "Dual", "Treating", "Full", "Third", "Party", "Designee", "Personal", "Identification", "Direct",
    "Deposit", "Routing", "Checking", "Savings", "Refund", "Amount", "Owe", "Penalty", "Estimated", "Sign", "Print", "Type", "Title", "Employee", "Employer",
    "Schedule", "Attach", "Attachment", "Worksheet", "Instructions", "Publication", "Part", "Section", "Line", "Page", "Copy", "Table", "Sequence", "Statement",
    "Return", "Tax", "Income", "Credit", "Credits", "Payments", "Other", "Total", "Gross", "Net", "Taxable", "Adjustments", "Additional", "Business", "Profit", "Loss")}
_STOP_NAME_PARTS = {"the", "and", "for", "inc", "llc", "ltd", "co", "mr", "mrs", "ms", "dr", "jr", "sr", "ii", "iii"}


def _bare(word: str) -> str:
    """"Spouse’s" -> "spouse": the form of a word used to look it up in the list of form words."""
    return re.sub(r"['’]s$", "", word.casefold().strip("."))


def _normalise(text: str) -> str:
    return re.sub(r"[^0-9a-z]", "", text.casefold())


class NameDetector:
    category = Category.NAME

    def __init__(self, known_people: tuple[KnownPerson, ...] = ()):
        self._people = [p for p in known_people if p.first_name.strip() or p.last_name.strip()]
        self._patterns = [(self._canonical(p), pattern) for p in self._people for pattern in self._patterns_for(p)]

    def detect(self, text: str) -> list[Finding]:
        known = []
        for canonical, pattern in self._patterns:
            for match in pattern.finditer(text):
                known.append(Finding(self.category, match.start(), match.end(), match.group(), canonical))
        # A labelled name fully covered by a person we know IS that person: keep the known match, so every way
        # of writing the name gets the same token. If it is wider (a spouse who shares the surname, "Robert Lee"),
        # keep it: it is someone else, and the surname alone must not leave the first name behind.
        labelled = [f for f in self._labelled(text) if not any(k.start <= f.start and f.end <= k.end for k in known)]
        return known + labelled

    # ------------------------------------------------------------ known people
    @staticmethod
    def _canonical(person: KnownPerson) -> str:
        return _normalise(f"{person.first_name}{person.last_name}")

    @staticmethod
    def _words(text: str) -> str:
        """A name of several words (a surname such as "de la Cruz") may be written with any spacing between its words."""
        return r"[\s]+".join(re.escape(word) for word in text.split())

    @staticmethod
    def _patterns_for(person: KnownPerson) -> list[re.Pattern]:
        first_raw, last_raw, middle_raw = person.first_name.strip(), person.last_name.strip(), person.middle_name.strip()
        first, last, middle = NameDetector._words(first_raw), NameDetector._words(last_raw), NameDetector._words(middle_raw)
        gap = r"[\s]+"
        initial = rf"(?:{gap}[A-Za-z]\.?)?"
        forms = []
        if first and last:
            forms += [rf"{first}{initial}{gap}{last}", rf"{last},?{gap}{first}{initial}"]
            if middle:   # a name given in full: "Maria Elena Lopez", "Lopez, Maria Elena" and "Maria Elena"
                forms += [rf"{first}{gap}{middle}{gap}{last}", rf"{last},?{gap}{first}{gap}{middle}", rf"{first}{gap}{middle}"]
        for raw, form in ((first_raw, first), (last_raw, last)):  # a first or last name on its own (3+ letters, not a common word)
            if len(raw.replace(" ", "")) >= 3 and raw.casefold() not in _STOP_NAME_PARTS:
                forms.append(form)
        return [re.compile(rf"(?<![A-Za-z0-9]){form}(?![A-Za-z0-9])", re.I) for form in forms]

    # ------------------------------------------------------------ labelled names
    def _labelled(self, text: str) -> list[Finding]:
        found = []
        for match in _CANDIDATE.finditer(text):
            words = match.group(1).split()
            kept = []
            for word in words:
                if _bare(word) in _FORM_WORDS:
                    break
                kept.append(word)
            if len(kept) < 2:
                continue
            value = " ".join(kept)
            start = match.start(1)
            found.append(Finding(self.category, start, start + len(match.group(1)[: match.group(1).find(kept[-1]) + len(kept[-1])]), value, _normalise(value), guessed=True))
        for match in _AFTER_COLON.finditer(text):
            words = match.group(1).split()
            kept = [w for w in words if _bare(w) not in _FORM_WORDS and _bare(w) not in _STOP_NAME_PARTS]
            if len(kept) == len(words):
                found.append(Finding(self.category, match.start(1), match.end(1), match.group(1), _normalise(match.group(1)), guessed=True))
        for match in _SINGLE.finditer(text):   # "First name  Carlos   Last name  Silva": one word per box
            word = match.group(1)
            if _bare(word) not in _FORM_WORDS and _bare(word) not in _STOP_NAME_PARTS:
                found.append(Finding(self.category, match.start(1), match.end(1), word, _normalise(word), guessed=True))
        return found


_NAME_LABEL = re.compile(r"(?i)\bname\b")
_NOT_A_PERSON_LABEL = re.compile(r"(?i)\b(?:business|company|firm|employer|trade|entity|bank|school|institution|state|city|country|street|file|form|plan|payer|software)\b[^\n]{0,12}\bname\b")


def label_asks_for_name(label: str) -> bool:
    """The label (a few words of text above or beside a field) asks for a person's name."""
    last_line = label.strip().splitlines()[-1] if label.strip() else ""
    return bool(_NAME_LABEL.search(last_line)) and not _NOT_A_PERSON_LABEL.search(last_line)


def is_plain_name(value: str) -> bool:
    """1 to 4 capitalised words made only of letters (and . ' -): what a name looks like in a form field."""
    words = value.split()
    if not 1 <= len(words) <= 4 or (len(words) == 1 and len(words[0].strip(".")) <= 2):   # a lone "SE" or "IL" is a code, not a name
        return False
    return all(re.fullmatch(r"[A-Z][A-Za-z'’.-]*", w) and _bare(w) not in _FORM_WORDS and _bare(w) not in _STOP_NAME_PARTS for w in words)
