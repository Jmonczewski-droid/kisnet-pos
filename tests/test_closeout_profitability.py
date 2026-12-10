from datetime import date, datetime
from app.models import (
    Employee,
    MenuItem,
    Order,
    OrderItem,
    OrderItemIngredient,
    Party,
    TimeEntry,
)
from app.models.audit import AuditEntry


def test_cancel_then_close(client, db, login, tmp_path, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "EXPORT_DIR", str(tmp_path))
    owner, bar = login("ADM1"), login("BAR1")
    party = client.post(
        "/api/v1/parties", headers=bar, json={"seat": "BAR1", "party_name": "Guest"}
    ).json()
    menu = db.query(MenuItem).filter_by(name="Burger").one()
    order = client.post(
        f"/api/v1/parties/{party['id']}/send",
        headers=bar,
        json={"items": [{"menu_item_id": menu.id, "qty": 3}]},
    ).json()
    kitchen = login("KIT1")
    assert (
        client.post(
            f"/api/v1/tickets/{order['id']}/hot/bump", headers=kitchen
        ).status_code
        == 200
    )
    friday = "2026-12-04"
    eod = f"/api/v1/admin/end-of-day?date={friday}"
    url = f"/api/v1/admin/checks/{order['id']}/cancel"
    payload = {"day": friday, "reason": "Guest left before payment"}
    assert client.post(eod, headers=owner).status_code == 409
    assert list(tmp_path.iterdir()) == []
    assert client.post(url, headers=bar, json=payload).status_code == 403
    assert (
        client.post(url, headers=owner, json={**payload, "reason": " "}).status_code
        == 422
    )
    assert client.post(url, headers=owner, json=payload).json()["amount_cents"] == 4200
    assert client.post(url, headers=owner, json=payload).status_code == 409
    rows = client.get(f"/api/v1/admin/cancellations?day={friday}", headers=owner).json()
    assert rows[0]["items"][0]["qty"] == 3
    assert rows[0]["reason"] == payload["reason"]
    assert rows[0]["items"][0]["bumped"]
    usage = client.get(
        f"/api/v1/reports/food-usage?start={friday}&end={friday}", headers=owner
    ).json()
    assert usage["rows"]
    assert db.query(AuditEntry).filter_by(action="order.cancel").count() == 1
    assert db.get(Order, order["id"]).items[0].ingredients
    assert client.post(eod, headers=owner).status_code == 200
    assert "42.00" in (tmp_path / friday / "cancellations.csv").read_text()


def test_monthly_profit_and_principal(client, db, login):
    owner, staff = login("ADM1"), login("SRV1")
    worker = db.query(Employee).filter_by(code="SRV1").one()
    party = Party(
        seat="A1",
        party_name="Guest",
        party_size=1,
        created_by_id=worker.id,
        opened_at=datetime(2025, 3, 10),
    )
    db.add(party)
    db.flush()
    order = Order(
        party_id=party.id,
        status="completed",
        opened_at=party.opened_at,
        completed_at=party.opened_at,
    )
    db.add(order)
    db.flush()
    line = OrderItem(
        order_id=order.id,
        name="Soup",
        category="hot",
        qty=2,
        unit_price_cents=1000,
        sent_at=party.opened_at,
        created_by_id=worker.id,
    )
    db.add(line)
    db.flush()
    db.add(
        OrderItemIngredient(
            order_item_id=line.id, ingredient="Broth", qty=0.5, unit="cup"
        )
    )
    db.add(
        TimeEntry(
            employee_id=worker.id,
            clocked_in_at=datetime(2025, 3, 10, 15),
            clocked_out_at=datetime(2025, 3, 10, 16),
        )
    )
    db.commit()
    url = "/api/v1/owner/profitability?month=2025-03-01"
    assert client.get(url + "&export=true", headers=staff).status_code == 403
    assert client.get(url, headers=owner).json()["profit_cents"] is None
    for kind, name, unit, value in [
        ("ingredient", "Broth", "cup", "2"),
        ("wage", "SRV1", "hour", "10"),
    ]:
        assert (
            client.put(
                "/api/v1/owner/cost-rate",
                headers=owner,
                json={
                    "kind": kind,
                    "name": name,
                    "unit": unit,
                    "dollars": value,
                    "effective": "2025-01-01",
                },
            ).status_code
            == 200
        )
    assert (
        client.post(
            "/api/v1/owner/obligations",
            headers=owner,
            json={
                "name": "Loan",
                "category": "Debt",
                "principal_cents": 300,
                "amount_cents": 500,
                "due": "2025-03-05",
                "months": 1,
            },
        ).status_code
        == 200
    )
    report = client.get(url, headers=owner).json()
    assert [
        report[k + "_cents"]
        for k in ("sales", "food", "labor", "overhead", "profit", "obligations_due")
    ] == [2000, 200, 1000, 200, 600, 500]
    assert report["margin_percent"] == 30
    assert "profit,6.00" in client.get(url + "&export=true", headers=owner).text
