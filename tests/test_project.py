import asyncio
import os
from fastapi.testclient import TestClient

os.environ["DB_PATH"] = "data/test_beautyslot.db"
os.environ["ADMIN_IDS"] = "999999"
os.environ["MAIN_ADMIN_ID"] = "999999"

from app.db import init_db
from app.services import build_messenger_links, ensure_user_profile
from main import app


def test_messenger_links():
    links = build_messenger_links("8 (999) 123-45-67", "", "Анна")
    assert links["phone_normalized"] == "+79991234567"
    assert "wa.me/79991234567" in links["whatsapp"]
    assert "t.me/+79991234567" in links["telegram"]
    assert "max.ru/u/+79991234567" in links["max"]
    assert links["sms"].startswith("sms:+79991234567")


def test_full_api_flow():
    asyncio.run(init_db())
    profile = asyncio.run(ensure_user_profile(111222, "tester", "Тестер"))
    promo = profile["referral_code"]

    with TestClient(app) as client:
        res = client.get("/api/public/bootstrap")
        assert res.status_code == 200
        boot = res.json()
        assert len(boot["masters"]) >= 1
        assert len(boot["procedures"]) >= 1

        master_id = boot["masters"][0]["id"]
        proc_id = boot["procedures"][0]["id"]

        reg = client.post(
            "/api/public/register",
            json={
                "full_name": "Ольга Тестовая",
                "phone": "+79995554433",
                "master_id": master_id,
                "procedure_id": proc_id,
                "promo_code_used": promo,
                "notes": "Тест бета",
            },
        )
        assert reg.status_code == 200
        assert reg.json()["discount_percent"] > 0

        sup = client.post(
            "/api/public/support",
            json={"sender_name": "Ольга", "contact": "+79995554433", "message": "Вопрос по записи"},
        )
        assert sup.status_code == 200

        dash = client.get("/api/admin/dashboard", headers={"X-Admin-Id": "999999"})
        assert dash.status_code == 200
        data = dash.json()
        assert len(data["clients"]) >= 1
        assert "whatsapp" in data["clients"][0]["messenger_links"]
