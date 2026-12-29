import pytest

from accountantws_tui.domain import InvalidYearError, parse_years
from accountantws_tui.domain.years import MAX_YEARS


@pytest.mark.parametrize("entries,expected", [
    (["2024"], {2024}), (["2023, 2024"], {2023, 2024}), (["2023;2024 2025"], {2023, 2024, 2025}), (["2021-2023"], {2021, 2022, 2023}),
    (["2021 - 2022", "2024"], {2021, 2022, 2024}), (["2021\u20132022"], {2021, 2022}), (["2024", "2024, 2024"], {2024}), (["2022-2022"], {2022}),
    ([""], set()), ([], set()), (["  "], set()), (["2020,"], {2020}),
])
def test_what_people_type(entries, expected):
    assert parse_years(entries) == frozenset(expected)


@pytest.mark.parametrize("bad,why", [("abc", "not a year"), ("24", "not a year"), ("20245", "not a year"), ("2024-2021", "backwards"), ("1800", "outside"),
                                     ("2090-2200", "outside"), ("2020,x", "not a year"), ("2021-", "not a year")])
def test_bad_years_are_explained(bad, why):
    with pytest.raises(InvalidYearError, match=why):
        parse_years([bad])


def test_too_many_years_are_refused():
    with pytest.raises(InvalidYearError, match="more than"):
        parse_years([f"1990-{1990 + MAX_YEARS}"])
    assert len(parse_years([f"1990-{1990 + MAX_YEARS - 1}"])) == MAX_YEARS
