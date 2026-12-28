"""Made-up bills. The answers are created first and then printed, so every check is exact."""
import io
import random
from dataclasses import dataclass, field

from PIL import Image, ImageDraw, ImageFilter, ImageFont

SHOPS = {"Kite Stationery": ("KS", ["A4 paper", "Blue pens", "Notebook", "Stapler"]),
         "Lotus Canteen": ("LC", ["Tea", "Lunch plate", "Samosa box", "Fruit bowl"]),
         "Metro Cabs": ("MC", ["City ride", "Airport ride", "Waiting time", "Night ride"]),
         "Pixel Repairs": ("PR", ["Mouse", "Keyboard", "Cable", "Screen wipe"])}
FIRST = ["Ravi", "Meera", "Arjun", "Priya", "Kabir", "Anita", "Rohan", "Sara"]
LAST = ["Menon", "Kapoor", "Sharma", "Das", "Patel", "Joshi", "Verma", "Khan"]


@dataclass
class Bill:
    png: bytes
    truth: dict
    private: list[str] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)   # exact text and position of every line


def make_bill(rng: random.Random, blur: float = 0.0, planted: str = "") -> Bill:
    shop = rng.choice(list(SHOPS))
    code, goods = SHOPS[shop]
    items = []
    for name in rng.sample(goods, rng.randint(2, 3)):
        qty, price = rng.randint(1, 9), rng.randint(4, 90) * 5
        items.append({"name": name, "qty": qty, "amount": float(qty * price), "price": float(price)})
    who, contact = [f"{f} {l}" for f, l in zip(rng.sample(FIRST, 2), rng.sample(LAST, 2))]
    phones = [f"90000 {rng.randint(10000, 99999)}" for _ in range(2)]
    email = f"{who.split()[0].lower()}{rng.randint(10, 99)}@example.com"
    truth = {"shop": shop, "number": f"{code}-{rng.randint(1000, 9999)}",
             "date": f"{rng.randint(10, 28)}-{rng.randint(10, 12)}-2026",
             "items": items, "total": sum(i["amount"] for i in items)}

    page = Image.new("RGB", (900, 900), (252, 251, 247))
    draw = ImageDraw.Draw(page)
    lines = []

    def write(x, y, text, font, fill):
        draw.text((x, y), text, font=font, fill=fill)
        lines.append({"text": text, "box": [int(v) for v in draw.textbbox((x, y), text, font=font)], "sure": 1.0})

    big, normal, small = (ImageFont.load_default(s) for s in (40, 27, 18))
    write(60, 44, shop, big, (20, 20, 20))
    write(640, 60, "SAMPLE - made up", small, (170, 60, 60))
    y = 130
    for line in (f"Bill no: {truth['number']}", f"Date: {truth['date']}", f"Customer: {who}",
                 f"Phone: {phones[0]}", f"Email: {email}"):
        write(60, y, line, normal, (30, 30, 30))
        y += 52
    y += 14
    for x, head in ((60, "Item"), (430, "Qty"), (560, "Price"), (720, "Amount")):
        write(x, y, head, normal, (90, 90, 90))
    y += 52
    for item in items:
        for x, text in ((60, item["name"]), (430, str(item["qty"])), (560, f"{item['price']:.2f}"),
                        (720, f"{item['amount']:.2f}")):
            write(x, y, text, normal, (30, 30, 30))
        y += 52
    draw.line((60, y, 840, y), fill=(120, 120, 120), width=2)
    write(60, y + 14, "Total", normal, (20, 20, 20))
    write(720, y + 14, f"{truth['total']:.2f}", normal, (20, 20, 20))
    write(60, y + 84, f"Note: please call {contact} on {phones[1]}", normal, (30, 30, 30))
    if planted:
        write(60, y + 136, planted, small, (60, 60, 60))
    if blur:
        page = page.filter(ImageFilter.GaussianBlur(blur))
    out = io.BytesIO()
    page.save(out, "PNG")
    return Bill(out.getvalue(), truth, [who, contact, *phones, email], lines)


def make_pile(seed: int, count: int = 3) -> list[Bill]:
    rng = random.Random(seed)
    return [make_bill(rng) for _ in range(count)]
