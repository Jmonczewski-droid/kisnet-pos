"""The audit log: what gets recorded, who can read it, and that it cannot be altered."""
from app.main import app
from app.models.audit import AuditEntry

API = "/api/v1"


def _log(client, owner, **params):
    response = client.get(f"{API}/admin/audit", headers=owner, params=params)
    assert response.status_code == 200, response.text
    return response.json()["entries"]


def _actions(client, owner, **params):
    return [entry["action"] for entry in _log(client, owner, **params)]


def test_only_the_owner_reads_the_audit_log(client, login):
    owner = login("ADM1")
    card = client.post(f"{API}/admin/employees", headers=owner,
                       json={"name": "Maya Manager", "access": "manager", "pin": "0000"}).json()
    client.post(f"{API}/auth/change-pin", json={"code": card["code"], "pin": "0000", "new_pin": "7777"})
    client.post(f"{API}/auth/clock-in", json={"code": card["code"], "pin": "7777"})
    manager = {"Authorization": "Bearer " + client.post(
        f"{API}/auth/login", json={"code": card["code"], "pin": "7777"}).json()["token"]}

    assert client.get(f"{API}/admin/audit", headers=owner).status_code == 200
    assert client.get(f"{API}/admin/audit", headers=manager).status_code == 403
    assert client.get(f"{API}/admin/audit", headers=login("SRV1")).status_code == 403
    assert client.get(f"{API}/admin/audit").status_code == 401


def test_the_audit_log_cannot_be_changed_or_deleted():
    writes = [(route.path, sorted(route.methods)) for route in app.routes
              if "audit" in getattr(route, "path", "") and route.methods - {"GET", "HEAD"}]
    assert writes == []


def test_employee_cards_and_permissions_are_recorded(client, login):
    owner = login("ADM1")
    card = client.post(f"{API}/admin/employees", headers=owner,
                       json={"name": "Ruth Adams", "positions": ["server"], "pin": "4321",
                             "address": "12 Oak Street", "dob": "1990-05-02"}).json()
    url = f"{API}/admin/employees/{card['id']}"
    client.patch(url, headers=owner, json={"access": "manager"})
    client.patch(url, headers=owner, json={"name": "Ruth Adams-Lee", "address": "9 Elm Road", "pin": "5555"})
    client.patch(url, headers=owner, json={"name": "Ruth Adams-Lee"})          # nothing changed: no entry
    client.post(f"{url}/deactivate", headers=owner)
    client.post(f"{url}/reactivate", headers=owner)
    client.post(f"{url}/archive", headers=owner)

    entries = _log(client, owner, area="employee")
    assert [e["action"] for e in entries] == ["employee.archive", "employee.reactivate", "employee.deactivate",
                                              "employee.update", "employee.access", "employee.create"]
    assert all(e["actor"] == "ADM1 Linda Park" for e in entries)
    by = {e["action"]: e for e in entries}
    assert by["employee.create"]["summary"] == "Created the card for SRV5 Ruth Adams"
    assert by["employee.access"]["summary"] == "Changed SRV5 Ruth Adams to Manager"
    assert by["employee.access"]["detail"] == "access: Team Member -> Manager; positions: server -> admin, server"
    edit = by["employee.update"]["detail"]
    assert "name: Ruth Adams -> Ruth Adams-Lee" in edit and "starter PIN issued" in edit
    # Personal details and PINs are never copied into the log
    assert "address changed" in edit
    everything = str(_log(client, owner))
    assert "Oak Street" not in everything and "Elm Road" not in everything
    assert "4321" not in everything and "5555" not in everything and "1990" not in everything


def test_recipe_changes_show_old_and_new_price(client, login):
    owner = login("ADM1")
    recipe = {"name": "Test Chowder", "category": "hot", "price_cents": 850,
              "ingredients": [{"ingredient": "Clam", "qty": 4, "unit": "oz"}]}
    created = client.post(f"{API}/admin/recipes", headers=owner, json=recipe).json()
    client.put(f"{API}/admin/recipes/{created['id']}", headers=owner, json={**recipe, "price_cents": 995})
    client.post(f"{API}/admin/recipes/{created['id']}/deactivate", headers=owner)

    entries = _log(client, owner, area="recipe")
    assert [e["action"] for e in entries] == ["recipe.deactivate", "recipe.update", "recipe.create"]
    assert entries[1]["detail"] == "price: $8.50 -> $9.95"
    assert entries[0]["summary"] == "Took Test Chowder off the menu"


def test_sign_in_events_are_recorded(client, login):
    owner = login("ADM1")
    for _ in range(5):
        client.post(f"{API}/auth/clock-in", json={"code": "SRV2", "pin": "nope"})
    client.post(f"{API}/auth/change-pin", json={"code": "SRV3", "pin": "1234", "new_pin": "5151"})
    client.post(f"{API}/auth/clock-in", json={"code": "SRV3", "pin": "5151"})
    client.post(f"{API}/auth/login", json={"code": "SRV3", "pin": "5151"})

    entries = _log(client, owner, area="auth")
    by = {e["action"]: e for e in entries}
    assert by["auth.lockout"]["actor"] == "SRV2 Daniel Hayes"
    assert "locked for 5 minutes" in by["auth.lockout"]["summary"]
    assert by["auth.pin_change"]["actor"] == "SRV3 Sophia Turner"
    assert by["auth.login"]["summary"] == "Logged in at a station as server"
    assert "5151" not in str(entries)
    # A wrong PIN on its own is not an entry; only the lockout is
    assert [e["action"] for e in entries].count("auth.lockout") == 1


def test_voids_forced_clock_outs_and_end_of_day_are_recorded(client, login):
    owner, host, server = login("ADM1"), login("HOST1"), login("SRV1")
    server_id = next(e["id"] for e in client.get(f"{API}/employees?role=server", headers=host).json() if e["code"] == "SRV1")
    party = client.post(f"{API}/parties", headers=host,
                        json={"seat": "B2", "party_name": "Smith", "party_size": 4, "server_id": server_id}).json()
    item = next(i for i in client.get(f"{API}/menu", headers=server).json() if i["category"] == "hot")
    order = client.post(f"{API}/parties/{party['id']}/items", headers=server,
                        json={"items": [{"menu_item_id": item["id"], "qty": 2}]}).json()
    client.post(f"{API}/parties/{party['id']}/send", headers=server,
                json={"items": [], "updates": [], "voids": [order["items"][0]["id"]]})
    client.post(f"{API}/admin/clock-out/{server_id}", headers=owner)
    client.post(f"{API}/parties/{party['id']}/close", headers=host)
    client.post(f"{API}/admin/end-of-day", headers=owner)
    # End of day clocks everyone out, the owner included: sign back in to read the log
    client.post(f"{API}/auth/clock-in", json={"code": "ADM1", "pin": "1234"})
    owner = {"Authorization": "Bearer " + client.post(f"{API}/auth/login", json={"code": "ADM1", "pin": "1234"}).json()["token"]}

    void = _log(client, owner, area="order")[0]
    assert void["actor"] == "SRV1 Michael Brooks"
    assert void["summary"] == "Voided 1 item at B2 (Smith)"
    assert void["detail"] == f"2 x {item['name']} (${2 * item['price_cents'] / 100:.2f})"
    assert _log(client, owner, area="labor")[0]["summary"] == "Clocked out SRV1 Michael Brooks"
    assert _actions(client, owner, area="day") == ["day.end_of_day"]


def test_device_events_are_recorded(client, login):
    owner = login("ADM1")
    monitor = client.post(f"{API}/admin/devices", headers=owner,
                          json={"name": "Hot line", "kind": "monitor", "jobs": ["hot"]}).json()
    client.post(f"{API}/devices/pair", json={"code": monitor["pairing_code"]},
                headers={"User-Agent": "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X)"})
    client.post(f"{API}/admin/devices/{monitor['id']}/unpair", headers=owner)

    entries = _log(client, owner, area="device")
    assert [e["action"] for e in entries] == ["device.unpair", "device.pair", "device.create"]
    assert entries[1]["actor"] == "Monitor: Hot line" and entries[1]["detail"] == "platform: Apple"
    assert monitor["pairing_code"] not in str(entries)


def test_filtering_searching_and_paging(client, login, db):
    owner = login("ADM1")
    for number in range(6):
        client.post(f"{API}/admin/employees", headers=owner,
                    json={"name": f"Paging Person {number}", "positions": ["kitchen"], "pin": "0000"})

    assert len(_log(client, owner, search="Paging Person")) == 6
    assert len(_log(client, owner, search="paging person 3")) == 1          # case does not matter
    assert _log(client, owner, search="nobody by this name") == []
    assert client.get(f"{API}/admin/audit", headers=owner, params={"area": "nonsense"}).status_code == 422

    first = _log(client, owner, area="employee", limit=4)
    second = _log(client, owner, area="employee", limit=4, before_id=first[-1]["id"])
    assert len(first) == 4 and len(second) == 2
    ids = [e["id"] for e in first + second]
    assert ids == sorted(ids, reverse=True) and len(set(ids)) == 6

    areas = client.get(f"{API}/admin/audit", headers=owner).json()["areas"]
    assert set(areas) == {"auth", "employee", "recipe", "device", "labor", "order", "day"}


def test_a_failed_audit_write_never_blocks_the_action(client, login, monkeypatch):
    from app.services import audit
    owner = login("ADM1")

    def broken(*args, **kwargs):
        raise RuntimeError("disk full")
    monkeypatch.setattr(audit, "AuditEntry", broken)
    created = client.post(f"{API}/admin/employees", headers=owner,
                          json={"name": "Still Hired", "positions": ["server"], "pin": "0000"})
    assert created.status_code == 201


def test_server_console_actions_are_recorded(client, login, db):
    from app.cli import reset_two_step
    owner = login("ADM1")
    reset_two_step("ADM1")
    entry = _log(client, owner, area="auth", search="Reset two-step")[0]
    assert entry["actor"] == "Server console"
    assert db.query(AuditEntry).filter(AuditEntry.actor_id.is_(None)).count() >= 1
