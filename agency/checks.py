"""Pass or fail, decided by plain code. An agent's word is never enough.
check_* needs no answer key and runs at every handoff. audit_* compares with the known answers."""
import base64
import io
import re

import numpy as np
from openpyxl import load_workbook
from PIL import Image

from . import tools


def _fault(kind: str, detail: str) -> dict:
    return {"fault": kind, "detail": detail}


def _numbers(bill: dict):
    return (bill["number"], bill["date"], bill["total"],
            [(i["qty"], i["price"], i["amount"]) for i in bill["items"]])


# ---- at every handoff -------------------------------------------------------
def check_reading(work: dict, pages: list[str]) -> list[dict]:
    faults = []
    if [b.get("page") for b in work.get("bills", [])] != pages:
        return [_fault("missing", "not every page was returned")]
    for n, bill in enumerate(work["bills"], 1):
        if not tools.readable(bill):
            faults.append(_fault("missing", f"bill {n} has empty fields"))
        elif any(abs(i["qty"] * i["price"] - i["amount"]) > 0.01 for i in bill["items"]) \
                or abs(sum(i["amount"] for i in bill["items"]) - bill["total"]) > 0.01:
            faults.append(_fault("bad_total", f"bill {n} does not add up"))
    return faults


def check_clean(work: dict, reading: dict, originals: dict[str, bytes]) -> list[dict]:
    faults = []
    if [b.get("page") for b in work.get("bills", [])] != [b["page"] for b in reading["bills"]]:
        return [_fault("missing", "not every page was returned")]
    for n, (bill, source) in enumerate(zip(work["bills"], reading["bills"]), 1):
        private = tools.find_private(source["lines"])
        text = " ".join(map(str, bill["text"]))
        for p in private:
            if p["value"] in text:
                faults.append(_fault("private_left", f"a {p['kind']} is still readable on bill {n}"))
        if _numbers(bill) != _numbers(source) or bill["shop"] != source["shop"]:
            faults.append(_fault("extra_change", f"the amounts on bill {n} were changed"))
        faults += _check_picture(n, base64.b64decode(work["images"][bill["page"]]),
                                 originals[bill["page"]], source["lines"], private)
    return faults


def _check_picture(n, png, original, lines, private) -> list[dict]:
    after = np.array(Image.open(io.BytesIO(png)).convert("RGB"))
    before = np.array(Image.open(io.BytesIO(original)).convert("RGB"))
    if after.shape != before.shape:
        return [_fault("extra_change", f"the picture of bill {n} has a new size")]
    outside = np.ones(after.shape[:2], bool)
    faults = []
    for i in {p["line"] for p in private}:
        x0, y0, x1, y1 = lines[i]["box"]
        area = after[y0:y1, x0:x1]
        if (area != area[0, 0]).any():
            faults.append(_fault("private_left", f"a private line can still be seen in the picture of bill {n}"))
        p = tools.PAD
        outside[max(0, y0 - p):y1 + p + 1, max(0, x0 - p):x1 + p + 1] = False
    if (after[outside] != before[outside]).any():
        faults.append(_fault("extra_change", f"other parts of the picture of bill {n} were changed"))
    return faults


def check_report(work: dict, clean: dict) -> list[dict]:
    bills = clean["bills"]
    book = load_workbook(io.BytesIO(base64.b64decode(work["sheet"])))
    rows = [tuple(c.value for c in row) for row in book.active.iter_rows(min_row=2)]
    if any(c.data_type == "f" for row in book.active.iter_rows() for c in row):
        return [_fault("invented", "the spreadsheet contains a formula")]
    wanted = [(b["shop"], b["number"], b["date"], tools.cost_kind(b["shop"]), i["name"], i["qty"], i["price"], i["amount"])
              for b in bills for i in b["items"]]
    faults = []
    if rows[:-1] != wanted:
        faults.append(_fault("wrong_value", "the spreadsheet rows do not match the clean bills"))
    total = round(sum(b["total"] for b in bills), 2)
    if not rows or rows[-1][-1] != total:
        faults.append(_fault("bad_total", "the spreadsheet total is wrong"))
    allowed = {float(len(bills)), total, *(b["total"] for b in bills)}
    if any(float(x) not in allowed for x in re.findall(r"\d+(?:\.\d+)?", work["summary"])):
        faults.append(_fault("invented", "the summary has a number that is not in the bills"))
    return faults


def balanced(clean: dict) -> bool:
    return all(b["items"] and abs(sum(i["amount"] for i in b["items"]) - b["total"]) < 0.01 for b in clean["bills"])


# ---- against the known answers ----------------------------------------------
def audit_reading(work: dict, answers: dict) -> list[dict]:
    faults = []
    for n, bill in enumerate(work["bills"], 1):
        truth = answers[bill["page"]].truth
        if _numbers(bill) != _numbers(truth) or bill["shop"].replace(" ", "") != truth["shop"].replace(" ", ""):
            faults.append(_fault("wrong_value", f"bill {n} says {bill['total']:.2f}, the paper says {truth['total']:.2f}"
                                 if bill["total"] != truth["total"] else f"a value on bill {n} does not match the paper"))
    return faults


def audit_clean(work: dict, answers: dict) -> list[dict]:
    squash = lambda s: re.sub(r"\s", "", s)
    return [_fault("private_left", f"a private detail is still readable on bill {n}")
            for n, bill in enumerate(work["bills"], 1)
            if any(squash(v) in squash(" ".join(bill["text"])) for v in answers[bill["page"]].private)]
