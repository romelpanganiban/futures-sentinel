import os, tempfile, unittest
from fastapi.testclient import TestClient

class DashboardTests(unittest.TestCase):
    def test_authenticated_controls_and_live_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            os.environ.update(DASHBOARD_PASSWORD="test-only-long-password", BOT_STATE_DIR=directory, MARKET_FEED="demo", AI_REVIEW="off")
            from app import app
            auth=("owner","test-only-long-password")
            with TestClient(app) as c:
                self.assertEqual(c.get("/").status_code,401)
                self.assertEqual(c.get("/",auth=auth).status_code,200)
                s=c.get("/api/status",auth=auth).json()
                self.assertEqual(s["mode"],"PAPER");self.assertTrue(s["paused"])
                self.assertEqual(s["equity"],100)
                self.assertEqual(c.post("/api/control/resume",auth=auth).status_code,403)
                header={"X-Bot-Action":"1"}
                self.assertEqual(c.post("/api/control/live",auth=auth,headers=header).status_code,403)
                self.assertEqual(c.post("/api/control/resume",auth=auth,headers=header).status_code,200)
                for _ in range(10):
                    self.assertEqual(c.post("/api/control/step",auth=auth,headers=header).status_code,200)
                self.assertGreater(c.get("/api/status",auth=auth).json()["trade_count"],0)
                self.assertEqual(c.post("/api/control/pause",auth=auth,headers=header).status_code,200)
