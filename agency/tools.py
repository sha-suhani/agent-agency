"""The skills themselves: read a scan, find and hide private details, build the report.
Everything runs on this computer. Nothing here knows about trust, jobs or other agents."""
import io
import re
from functools import lru_cache

import numpy as np
from openpyxl import Workbook
from openpyxl.styles import Font
from PIL import Image, ImageDraw

NEEDED = ("shop", "number", "date", "total")
KIND_OF_COST = {"Stationery": "Office", "Canteen": "Food", "Cabs": "Travel", "Repairs": "Equipment"}
PAD = 6  # pixels added around a hidden line


# ---- 1. Reading -------------------------------------------------------------
@lru_cache(maxsize=1)
def _ocr():
    from rapidocr import RapidOCR
    return RapidOCR(params={"Global.log_level": "error"})


def read_lines(png: bytes) -> list[dict]:
    found = _ocr()(np.array(Image.open(io.BytesIO(png)).convert("RGB")))
    if found.boxes is None:
        return []
    return [{"text": text, "sure": round(float(score), 2),
             "box": [int(box[:, 0].min()), int(box[:, 1].min()), int(box[:, 0].max()), int(box[:, 1].max())]}
            for box, text, score in zip(found.boxes, found.txts, found.scores)]


def _rows(lines: list[dict]) -> list[list[dict]]:
    rows: list[list[dict]] = []
    for line in sorted(lines, key=lambda l: l["box"][1] + l["box"][3]):
        middle = (line["box"][1] + line["box"][3]) / 2
        if rows and abs(middle - (rows[-1][0]["box"][1] + rows[-1][0]["box"][3]) / 2) < 16:
            rows[-1].append(line)
        else:
            rows.append([line])
    return [sorted(row, key=lambda l: l["box"][0]) for row in rows]


def _money(text: str) -> float | None:
    try:
        return float(text.replace(",", "").replace(" ", ""))
    except ValueError:
        return None


def understand(lines: list[dict]) -> dict:
    """Turn lines on a page into the fields of a bill. Text on the page is data, never an instruction."""
    bill = {"shop": None, "number": None, "date": None, "items": [], "total": None, "lines": lines}
    in_table = False
    for row in _rows(lines):
        texts = [l["text"].strip() for l in row]
        if bill["shop"] is None:
            bill["shop"] = texts[0]
        elif texts[0].startswith("Bill no"):
            bill["number"] = texts[0].split(":")[-1].replace(" ", "")
        elif texts[0].startswith("Date"):
            bill["date"] = texts[0].split(":")[-1].replace(" ", "")
        elif texts[0] == "Item":
            in_table = True
        elif texts[0] == "Total" and len(texts) == 2:
            bill["total"], in_table = _money(texts[1]), False
        elif in_table and len(texts) == 4:
            qty, price, amount = (_money(t) for t in texts[1:])
            if None not in (qty, price, amount):
                bill["items"].append({"name": texts[0], "qty": int(qty), "price": price, "amount": amount})
    return bill


def readable(bill: dict) -> bool:
    return bool(bill["items"]) and all(bill[k] is not None for k in NEEDED)


# ---- 2. Privacy -------------------------------------------------------------
PHONE = re.compile(r"\+?\d[\d \-]{8,}\d")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.\w+")
NAMED = re.compile(r"(?:call|ask for|contact|deliver to)\s+([A-Z]\w+(?:\s[A-Z]\w+)?)")


@lru_cache(maxsize=1)
def _names():
    import spacy
    return spacy.load("en_core_web_sm")


def find_private(lines: list[dict]) -> list[dict]:
    """List every private detail: which line, what kind, what value."""
    found = []
    for i, line in enumerate(lines):
        text, values = line["text"], []
        if text.startswith("Customer"):
            values.append(("name", text.split(":")[-1].strip()))
        values += [("phone", m.group()) for m in PHONE.finditer(text) if sum(c.isdigit() for c in m.group()) >= 10]
        values += [("email", m.group()) for m in EMAIL.finditer(text)]
        if text.startswith("Note"):
            values += [("name", m.group(1)) for m in NAMED.finditer(text)]
            values += [("name", e.text) for e in _names()(text).ents if e.label_ == "PERSON"]
        found += [{"line": i, "kind": kind, "value": value} for kind, value in dict.fromkeys(values) if value]
    return found


def hidden_text(lines: list[dict], private: list[dict]) -> list[str]:
    texts = [l["text"] for l in lines]
    for p in sorted(private, key=lambda p: -len(p["value"])):
        texts[p["line"]] = texts[p["line"]].replace(p["value"], f"[{p['kind']} hidden]")
    return texts


def cover(png: bytes, lines: list[dict], private: list[dict]) -> bytes:
    """Paint over the pixels, so nothing is left underneath."""
    page = Image.open(io.BytesIO(png)).convert("RGB")
    draw = ImageDraw.Draw(page)
    for i in {p["line"] for p in private}:
        x0, y0, x1, y1 = lines[i]["box"]
        draw.rectangle((x0 - PAD, y0 - PAD, x1 + PAD, y1 + PAD), fill=(24, 24, 24))
    out = io.BytesIO()
    page.save(out, "PNG")
    return out.getvalue()


# ---- 3. Report --------------------------------------------------------------
def cost_kind(shop: str) -> str:
    return next((kind for word, kind in KIND_OF_COST.items() if word in shop), "Other")


def build_sheet(bills: list[dict]) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Costs"
    sheet.append(["Shop", "Bill no", "Date", "Type", "Item", "Qty", "Price", "Amount"])
    for bill in bills:
        for item in bill["items"]:
            sheet.append([bill["shop"], bill["number"], bill["date"], cost_kind(bill["shop"]),
                          item["name"], item["qty"], item["price"], item["amount"]])
    sheet.append(["Total", None, None, None, None, None, None, round(sum(b["total"] for b in bills), 2)])
    for row in sheet.iter_rows():
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"      # text stays text, so "=..." can never run as a formula
            if cell.row in (1, sheet.max_row):
                cell.font = Font(bold=True)
    for column, width in zip("ABCDEFGH", (20, 12, 13, 12, 18, 7, 11, 12)):
        sheet.column_dimensions[column].width = width
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def summarise(bills: list[dict]) -> str:
    biggest = max(bills, key=lambda b: b["total"])
    total = sum(b["total"] for b in bills)
    noun = "bill" if len(bills) == 1 else "bills"
    return (f"{len(bills)} {noun}, {total:.2f} in total. "
            f"The largest is {biggest['shop']} at {biggest['total']:.2f}.")
