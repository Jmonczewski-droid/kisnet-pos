from decimal import Decimal
from uuid import uuid4
from app.models import MenuItem, OrderItemIngredient, StockEvent


def test_count_receipts_recipe_variance_and_frozen_cost(client, db, login):
    owner, staff = login("ADM1"), login("BAR1")
    base = "/api/v1/inventory"

    def post(path, data=None, headers=owner):
        r = client.post(base + path, json=data, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    spot = {
        "area": "Dry storage",
        "rack": "Left",
        "shelf": "Top",
        "name": "Sauce",
        "base": "oz",
        "options": ["oz", "tub"],
        "factors": {"tub": 10},
    }
    assert client.post(base + "/spots", json=spot, headers=staff).status_code == 403
    first = post("/spots", spot)["id"]
    second = post("/spots", {**spot, "area": "Line", "options": ["oz"]})["id"]
    item = client.get(base, headers=owner).json()["items"][0]["id"]

    def count(a, b):
        sheet = post("/counts", headers=staff)["id"]
        path = f"/counts/{sheet}"
        assert client.post(base + path + "/submit", headers=staff).status_code == 409
        for sid, amounts in [(first, a), (second, b)]:
            r = client.put(
                base + path + f"/entries/{sid}",
                headers=staff,
                json={"revision": 0, "amounts": amounts},
            )
            assert r.status_code == 200, r.text
        assert (
            client.put(
                base + path + f"/entries/{first}",
                headers=staff,
                json={"revision": 0, "amounts": {"oz": 2}},
            ).status_code
            == 409
        )
        post(path + "/submit", headers=staff)
        assert client.post(base + path + "/accept", headers=staff).status_code == 403
        post(path + "/accept")
        post(path + "/accept")
        return path, client.get(base + path, headers=owner).json()["report"][0]

    _, baseline = count({"tub": 10}, {"oz": 0})
    assert baseline["opening"] is None and Decimal(baseline["closing"]) == 100
    data = {
        "item_id": item,
        "quantity": "1",
        "unit": "case",
        "pack_size": "50",
        "unit_price": "4",
        "freight": 0,
        "reference": "Invoice 12",
        "invoice_date": "2026-12-10",
        "request_id": str(uuid4()),
    }
    post("/receipts", data)
    post("/receipts", data)
    assert db.query(StockEvent).count() == 1
    party = client.post(
        "/api/v1/parties", headers=staff, json={"seat": "BAR1", "party_name": "Test"}
    ).json()
    menu = db.query(MenuItem).filter_by(name="Burger").one()
    ticket = client.post(
        f"/api/v1/parties/{party['id']}/send",
        headers=staff,
        json={"items": [{"menu_item_id": menu.id, "qty": 2}]},
    ).json()
    db.add(
        OrderItemIngredient(
            order_item_id=ticket["items"][0]["id"],
            ingredient="Sauce",
            unit="oz",
            qty=40,
        )
    )
    db.commit()
    path, row = count({"tub": 6}, {"oz": 5})
    assert [
        Decimal(row[k]) for k in ("received", "closing", "actual", "recipe", "variance")
    ] == [50, 65, 85, 80, -5]
    assert (row["usage_value"], row["variance_value"]) == ("6.80", "-0.40")
    post("/price", {"item_id": item, "price": ".10"})
    r = client.get(base + path + "/export", headers=owner)
    assert "6.80,-0.40" in r.text
    assert client.get(base + path + "/export", headers=staff).status_code == 403
