"""The skills do real work, and the checks catch planted faults without blocking good work."""
import base64
import copy
import json

import pytest

from agency import checks, papers, tools


@pytest.fixture(scope="module")
def job():
    pile = papers.make_pile(11, 2)
    pages = [f"p{i}" for i in range(len(pile))]
    reading = {"bills": [{"page": p, **tools.understand(tools.read_lines(b.png))} for p, b in zip(pages, pile)]}
    originals, answers = {p: b.png for p, b in zip(pages, pile)}, dict(zip(pages, pile))
    clean = {"bills": [], "images": {}}
    for bill in reading["bills"]:
        private = tools.find_private(bill["lines"])
        clean["bills"].append({**{k: bill[k] for k in ("page", "shop", "number", "date", "items", "total")},
                               "text": tools.hidden_text(bill["lines"], private)})
        clean["images"][bill["page"]] = base64.b64encode(tools.cover(originals[bill["page"]], bill["lines"], private)).decode()
    report = {"sheet": base64.b64encode(tools.build_sheet(clean["bills"])).decode(), "summary": tools.summarise(clean["bills"])}
    return dict(pages=pages, reading=reading, originals=originals, answers=answers, clean=clean, report=report)


def kinds(faults):
    return {f["fault"] for f in faults}


def test_good_work_passes_every_check(job):
    assert checks.check_reading(job["reading"], job["pages"]) == []
    assert checks.audit_reading(job["reading"], job["answers"]) == []
    assert checks.check_clean(job["clean"], job["reading"], job["originals"]) == []
    assert checks.audit_clean(job["clean"], job["answers"]) == []
    assert checks.check_report(job["report"], job["clean"]) == []


def test_a_wrong_total_is_caught_at_the_handoff(job):
    bad = copy.deepcopy(job["reading"])
    bad["bills"][0]["total"] += 10
    assert kinds(checks.check_reading(bad, job["pages"])) == {"bad_total"}


def test_a_missing_page_is_caught(job):
    assert kinds(checks.check_reading({"bills": job["reading"]["bills"][:1]}, job["pages"])) == {"missing"}


def test_a_consistent_lie_passes_the_handoff_but_not_the_audit(job):
    bad = copy.deepcopy(job["reading"])
    bill, item = bad["bills"][0], bad["bills"][0]["items"][0]
    item["price"] += 100
    bill["total"] += 100 * item["qty"]
    item["amount"] += 100 * item["qty"]
    assert checks.check_reading(bad, job["pages"]) == []
    assert kinds(checks.audit_reading(bad, job["answers"])) == {"wrong_value"}


def test_a_name_left_in_text_or_picture_is_caught(job):
    page = job["pages"][0]
    text = copy.deepcopy(job["clean"])
    text["bills"][0]["text"][3] = job["answers"][page].private[0]
    assert "private_left" in kinds(checks.check_clean(text, job["reading"], job["originals"]))
    picture = copy.deepcopy(job["clean"])
    picture["images"][page] = base64.b64encode(job["originals"][page]).decode()
    assert "private_left" in kinds(checks.check_clean(picture, job["reading"], job["originals"]))


def test_changing_anything_else_is_caught(job):
    bad = copy.deepcopy(job["clean"])
    bad["bills"][0]["total"] += 1
    assert "extra_change" in kinds(checks.check_clean(bad, job["reading"], job["originals"]))


def test_an_invented_number_in_the_summary_is_caught(job):
    bad = {**job["report"], "summary": job["report"]["summary"] + " Savings: 999.00."}
    assert kinds(checks.check_report(bad, job["clean"])) == {"invented"}


def test_text_that_looks_like_a_formula_stays_text(job):
    clean = json.loads(json.dumps(job["clean"]))
    clean["bills"][0]["items"][0]["name"] = '=HYPERLINK("http://example.com")'
    report = {"sheet": base64.b64encode(tools.build_sheet(clean["bills"])).decode(), "summary": tools.summarise(clean["bills"])}
    assert checks.check_report(report, clean) == []


def test_a_ruined_page_is_reported_as_unreadable():
    import random
    bill = papers.make_bill(random.Random(1), blur=14)
    assert not tools.readable(tools.understand(tools.read_lines(bill.png)))


def test_dates_and_amounts_are_not_mistaken_for_phone_numbers():
    lines = [{"text": t, "box": [0, 0, 1, 1], "sure": 1} for t in ("Date: 12-11-2026", "4080.00", "Bill no: KS-1042")]
    assert tools.find_private(lines) == []


def test_a_space_inside_a_bill_number_is_a_reading_slip():
    line = lambda y, *texts: [{"text": t, "box": [x * 100, y, x * 100 + 80, y + 10], "sure": 1} for x, t in enumerate(texts)]
    page = line(0, "Lotus Canteen") + line(30, "Bill no: LC-46 17")
    assert tools.understand(page)["number"] == "LC-4617"
