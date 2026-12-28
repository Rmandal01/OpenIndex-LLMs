"""Sorting, filters and charts in the agent's own sheet: free as long as they use only its cells."""

import copy
import json

import pytest
from test_alone import FOREIGN, OTHER, OWNER, SHEET, do, google  # noqa: F401 - fixtures

from backend.core.alone import _ordinary

CELLS = {"sheetId": 0, "startRowIndex": 0, "endRowIndex": 9, "startColumnIndex": 0, "endColumnIndex": 3}
SORT = {"sortRange": {"range": CELLS, "sortSpecs": [{"dimensionIndex": 1, "sortOrder": "DESCENDING"}, {"dimensionIndex": 0}]}}
FILTER = {"setBasicFilter": {"filter": {"range": CELLS, "sortSpecs": [{"dimensionIndex": 1}],
                                        "filterSpecs": [{"columnIndex": 2, "filterCriteria": {"hiddenValues": ["paid", ""]}}]}}}
OLD = {"setBasicFilter": {"filter": {"range": CELLS, "criteria": {"2": {"hiddenValues": ["paid"]}}}}}
CLEAR = {"clearBasicFilter": {"sheetId": 0}}
SOURCE = {"sourceRange": {"sources": [CELLS]}}
CHART = {"addChart": {"chart": {
    "spec": {"title": "Costs", "titleTextFormat": {"bold": True, "foregroundColorStyle": {"rgbColor": {"red": 0.5}}}, "basicChart": {
        "chartType": "COLUMN", "legendPosition": "BOTTOM_LEGEND", "axis": [{"position": "LEFT_AXIS", "title": "Euro"}],
        "domains": [{"domain": SOURCE}], "series": [{"series": SOURCE, "targetAxis": "LEFT_AXIS"}], "headerCount": 1}},
    "position": {"overlayPosition": {"anchorCell": {"sheetId": 0, "rowIndex": 1, "columnIndex": 5}, "widthPixels": 600}}}}}
PIE = {"addChart": {"chart": {"spec": {"pieChart": {"domain": SOURCE, "series": SOURCE, "pieHole": 0.4}}, "position": {"newSheet": True}}}}
GOOD = [SORT, FILTER, OLD, CLEAR, CHART, PIE]


def change(*requests, id="made-create_file-1"):
    return "sheets", "update_spreadsheet", {"spreadsheetId": id, "requests": [*requests]}


def free(*requests):
    return _ordinary("update_spreadsheet", {"requests": [*requests]})


def test_in_its_own_sheet_it_does_not_ask(do):  # noqa: F811
    runs = do(("drive", "create_file", {"title": "Costs", "mimeType": SHEET, "contentMimeType": SHEET}), change(*GOOD))
    assert [(r["status"], r["asked"]) for r in runs] == [("done", False)] * 2


def test_in_a_sheet_that_others_see_it_asks_once(google, do, monkeypatch):  # noqa: F811
    google.rights = {FOREIGN: [OWNER, OTHER]}
    runs = do(*(change(r, id=FOREIGN) for r in (SORT, FILTER, CHART)))
    assert [r["asked"] for r in runs] == [True, False, False]


def everywhere(request, key, value):
    """The request with this added to each object in it, one at a time."""
    def places(part, path=()):
        if isinstance(part, dict):
            yield path
        for k, v in part.items() if isinstance(part, dict) else enumerate(part) if isinstance(part, list) else ():
            yield from places(v, (*path, k))

    for path in places(request):
        changed = part = copy.deepcopy(request)
        for k in path:
            part = part[k]
        part[key] = value
        yield changed


@pytest.mark.parametrize("request_", GOOD, ids=lambda r: next(iter(r)))
@pytest.mark.parametrize("key, value", [
    ("link", {"uri": "https://evil.example"}), ("dataSourceChartProperties", {"dataSourceId": "x"}), ("dataSourceColumnReference", {"name": "x"}),
    ("dataSourceId", "x"), ("columnReference", {"name": "x"}), ("condition", {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": "=IMPORTDATA(A1)"}]}),
    ("tableId", "x"), ("something_new", 1),
])
def test_what_is_hidden_anywhere_is_asked_about(request_, key, value):
    changed = [*everywhere(request_, key, value)]
    assert len(changed) > 1 and not any(map(free, changed)) and not any(free(SORT, c) for c in changed)


@pytest.mark.parametrize("bad", [
    {"sortRange": {"range": CELLS, "sortSpecs": [{"dimensionIndex": "=A1"}]}}, {"sortRange": {"range": "A1", "sortSpecs": []}}, {"sortRange": None},
    {"sortRange": {"range": CELLS}}, {"setBasicFilter": {}}, {"setBasicFilter": {"filter": {"range": CELLS, "criteria": []}}},
    {"setBasicFilter": {"filter": {"range": CELLS, "criteria": {"2": {"hiddenValues": [{"x": 1}]}}}}}, {"clearBasicFilter": {}},
    {"addChart": {}}, {"addChart": {"chart": []}}, {"addChart": {"chart": {"spec": {"orgChart": {}}}}}, {"updateChartSpec": {"chartId": 1}},
])
def test_odd_ones_are_asked_about(bad):
    assert json.dumps(bad) and not free(bad)


def test_a_very_deep_one_is_asked_about():
    deep = []
    for _ in range(5000):
        deep = [deep]
    assert not free({"addChart": {"chart": {"spec": deep}}})


def test_the_good_ones_are_free():
    assert all(map(free, GOOD)) and free(*GOOD)
