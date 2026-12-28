"""Extra names to redact besides the client's own (a spouse, children...): parsing, matching, and how they reach the pipeline."""
from pathlib import Path

import pytest

from accountantws_tui.api import ApiError, Category, Client, ClientFile, UploadType
from accountantws_tui.domain import ClientFilesExporter, ExportRequest, InvalidNameError, parse_extra_names, people_from_names
from accountantws_tui.domain.names import MAX_EXTRA_NAMES, MAX_NAME_LENGTH, person_from_name
from accountantws_tui.domain.redaction import KnownPerson
from accountantws_tui.domain.redaction.categories import DEFAULT_CATEGORIES
from accountantws_tui.domain.redaction.detectors import DetectionContext
from accountantws_tui.domain.redaction.text_engine import TextRedactor
from accountantws_tui.domain.redaction.tokens import TokenFactory

KEY = b"k" * 32
ANN = KnownPerson("Ann", "Lee")


def engine(*extra: str):
    context = DetectionContext((ANN,) + people_from_names(extra))
    return TextRedactor(frozenset(DEFAULT_CATEGORIES), context, TokenFactory(KEY))


def names_found(text, *extra):
    return sorted({f.value for f in engine(*extra).find(text)})


# ------------------------------------------------------------------------------------------------ parsing
def test_entries_are_split_on_semicolons_and_new_lines_trimmed_and_deduplicated_ignoring_case():
    assert parse_extra_names(["Maria Lopez; Carlos  Lopez\nSofia", "maria lopez", "  ", ";;"]) == ("Maria Lopez", "Carlos Lopez", "Sofia")


def test_a_comma_belongs_to_the_name_it_is_not_a_separator():
    assert parse_extra_names(["Lopez, Maria"]) == ("Lopez, Maria",)


def test_nothing_given_is_fine():
    assert parse_extra_names([]) == () and parse_extra_names([""]) == ()


@pytest.mark.parametrize("bad,why", [("123-45-6789", "digit"), ("Maria 2", "digit"), ("---", "no letters"), ("x" * (MAX_NAME_LENGTH + 1), "longer")])
def test_a_name_that_cannot_be_a_name_is_refused_without_repeating_it(bad, why):
    with pytest.raises(InvalidNameError) as error:
        parse_extra_names(["Fine Name", bad])
    assert why in str(error.value) and "name 2" in str(error.value) and bad not in str(error.value)


def test_too_many_names_are_refused():
    parse_extra_names([f"Name{'a' * i}" for i in range(1)])   # sanity
    many = [("Person" + "".join(chr(97 + int(d)) for d in str(i))) for i in range(MAX_EXTRA_NAMES + 1)]
    with pytest.raises(InvalidNameError, match="more than"):
        parse_extra_names(many)
    assert len(parse_extra_names(many[:MAX_EXTRA_NAMES])) == MAX_EXTRA_NAMES


# ------------------------------------------------------------------------------------------------ names -> people
@pytest.mark.parametrize("name,expected", [
    ("Sofia", KnownPerson("Sofia", "")),
    ("Maria Lopez", KnownPerson("Maria", "Lopez")),
    ("Maria Elena Lopez", KnownPerson("Maria", "Lopez", "Elena")),
    ("Lopez, Maria", KnownPerson("Maria", "Lopez")),
    ("de la Cruz, Maria Elena", KnownPerson("Maria", "de la Cruz", "Elena")),
    ("Lopez,", KnownPerson("Lopez", "")),
])
def test_how_a_name_is_read(name, expected):
    assert person_from_name(name) == expected


# ------------------------------------------------------------------------------------------------ matching
def test_without_the_extra_names_a_stranger_in_free_text_is_not_found():
    assert names_found("Maria Lopez signed for Carlos Lopez.") == []          # the limit of rules: they only know the client


def test_with_the_extra_names_they_are_found_and_the_client_still_is():
    assert names_found("Ann Lee, Maria Lopez and Carlos Lopez signed.", "Maria Lopez", "Carlos Lopez") == ["Ann Lee", "Carlos Lopez", "Maria Lopez"]


@pytest.mark.parametrize("text", ["Maria Lopez", "MARIA LOPEZ", "Lopez, Maria", "Maria E. Lopez", "Dear Maria,", "Mr. Lopez", "maria   lopez"])
def test_an_extra_name_is_found_in_every_way_it_is_written(text):
    assert [f.category.value for f in engine("Maria Lopez").find(text)] == ["name"], text


def test_a_name_given_in_full_with_a_middle_name_and_a_surname_of_several_words():
    assert names_found("Maria Elena Lopez", "Maria Elena Lopez") == ["Maria Elena Lopez"]
    assert names_found("Lopez, Maria Elena", "Maria Elena Lopez") == ["Lopez, Maria Elena"]
    assert names_found("Maria Elena", "Maria Elena Lopez") == ["Maria Elena"]
    assert names_found("Ms. de la Cruz  signed, and Maria de la  Cruz.", "de la Cruz, Maria") == ["Maria de la  Cruz", "de la Cruz"]


def test_the_same_person_gets_the_same_token_however_the_name_is_written():
    text, _ = engine("Maria Lopez").replace("Maria Lopez / Lopez, Maria / MARIA M. LOPEZ")
    assert len(set(token for token in text.split(" / "))) == 1 and "Maria" not in text and "Lopez" not in text


def test_different_people_get_different_tokens():
    text, _ = engine("Maria Lopez", "Carlos Lopez").replace("Maria Lopez and Carlos Lopez")
    left, right = text.split(" and ")
    assert left != right and "Lopez" not in text


def test_file_names_are_redacted_with_the_extra_names_too():
    assert "Lopez" not in engine("Maria Lopez").redact_filename("Maria Lopez W2.pdf")
    assert "Lopez" in engine().redact_filename("Maria Lopez W2.pdf")


def test_a_first_name_on_its_own_is_matched_but_a_very_short_one_only_inside_the_full_name():
    assert names_found("Sofia was here", "Sofia") == ["Sofia"]
    assert names_found("Li was here", "Li") == []                 # under 3 letters on its own: too common to match alone
    assert names_found("Wei Li was here", "Wei Li") == ["Wei Li"]


def test_other_words_are_left_alone():
    assert engine("Maria Lopez").replace("Wages 52,000.00 paid in Marietta")[0] == "Wages 52,000.00 paid in Marietta"


# ------------------------------------------------------------------------------------------------ the exporter passes them on
class FakeClients:
    def find_by_email(self, email):
        return Client(7, "Ann Lee", "ann@example.com", "Ann", "Lee") if email == "ann@example.com" else None


class FakeDocuments:
    def list_files(self, client, category, upload_type):
        return []

    def download(self, file, destination: Path):
        raise ApiError("never called")


class SpyFactory:
    def __init__(self):
        self.calls = []

    def for_client(self, known_people, categories):
        self.calls.append(known_people)

        class Redactor:
            def redact(self, source, destination): raise AssertionError("no files")
            def redact_name(self, name): return "NAME-X"
        return Redactor()


def request(tmp_path, redact=True, names=()):
    return ExportRequest("ann@example.com", 2024, frozenset(Category), frozenset(UploadType), tmp_path, redact=redact, extra_names=names)


def test_the_client_and_the_extra_names_all_reach_the_redaction(tmp_path):
    spy = SpyFactory()
    report = ClientFilesExporter(FakeClients(), FakeDocuments(), spy).export(request(tmp_path, names=("Maria Lopez", "Sofia")))
    assert spy.calls == [(KnownPerson("Ann", "Lee"), KnownPerson("Maria", "Lopez"), KnownPerson("Sofia", ""))]
    assert report.extra_names == 2


def test_no_extra_names_changes_nothing(tmp_path):
    spy = SpyFactory()
    report = ClientFilesExporter(FakeClients(), FakeDocuments(), spy).export(request(tmp_path))
    assert spy.calls == [(KnownPerson("Ann", "Lee"),)] and report.extra_names == 0


def test_names_are_ignored_when_redaction_is_off(tmp_path):
    report = ClientFilesExporter(FakeClients(), FakeDocuments(), SpyFactory()).export(request(tmp_path, redact=False, names=("Maria Lopez",)))
    assert report.extra_names == 0 and not report.redaction_enabled


def test_an_invalid_name_stops_the_export_before_anything_is_listed_or_downloaded(tmp_path):
    class Boom(FakeDocuments):
        def list_files(self, *args):
            raise AssertionError("must not list files")
    with pytest.raises(InvalidNameError):
        ClientFilesExporter(FakeClients(), Boom(), SpyFactory()).export(request(tmp_path, names=("123-45-6789",)))


# ------------------------------------------------------------------------------------------------ real names on disk
class FolderSpy(FakeDocuments):
    def __init__(self, files):
        self.files, self.saved = files, []

    def list_files(self, client, category, upload_type):
        return [f for f in self.files if f.category is category and f.upload_type is upload_type]

    def download(self, file, destination: Path):
        self.saved.append(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"x")


class PassThroughFactory:
    def for_client(self, known_people, categories):
        class Redactor:
            def redact(self, source, destination):
                from accountantws_tui.domain.redaction import RedactedFile
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(b"r")
                return RedactedFile(destination, __import__("collections").Counter())
            def redact_name(self, name): return "NAME-" + str(len(name))
        return Redactor()


def _file(name="Ann Lee w2.pdf"):
    return ClientFile(5, 7, name, 2024, Category.PERSONAL, UploadType.FROM_CLIENT, "W2", "", 1, "")


def test_real_names_name_the_folder_after_the_client_and_keep_the_file_names(tmp_path):
    docs = FolderSpy([_file()])
    report = ClientFilesExporter(FakeClients(), docs, PassThroughFactory()).export(ExportRequest("ann@example.com", 2024, frozenset(Category), frozenset(UploadType), tmp_path, real_names=True))
    assert report.real_names and report.saved[0].path == tmp_path / "Ann Lee_7/2024/personal/from_client/redacted/Ann Lee w2.pdf"
    assert report.saved[0].safe_name == "NAME-" + str(len("Ann Lee w2.pdf"))         # what is shown to others is still the redacted name


def test_without_real_names_the_folder_and_file_names_are_the_redacted_ones(tmp_path):
    docs = FolderSpy([_file()])
    report = ClientFilesExporter(FakeClients(), docs, PassThroughFactory()).export(ExportRequest("ann@example.com", 2024, frozenset(Category), frozenset(UploadType), tmp_path))
    assert not report.real_names and report.saved[0].path.parts[len(tmp_path.parts)] == "client_7" and "Ann" not in str(report.saved[0].path)


def test_with_redaction_off_the_real_names_are_always_used(tmp_path):
    docs = FolderSpy([_file()])
    report = ClientFilesExporter(FakeClients(), docs, None).export(ExportRequest("ann@example.com", 2024, frozenset(Category), frozenset(UploadType), tmp_path, redact=False))
    assert report.real_names and "Ann Lee_7" in str(report.saved[0].path)
