import base64
import http.client
import json
import tempfile
import threading
import unittest
from phone import PhoneBot, make_server
from urllib.parse import urlencode


class PhoneTests(unittest.TestCase):
    def test_local_phone_dashboard(self):
        with tempfile.TemporaryDirectory() as directory:
            bot = PhoneBot(state_dir=directory)
            password = "local-testing-only!"
            server = make_server(bot, password, 0)
            self.assertEqual(server.server_address[0], "127.0.0.1")
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            auth = {"Authorization": "Basic " + base64.b64encode(("owner:" + password).encode()).decode()}
            action = {**auth, "X-Bot-Action": "1"}

            def request(method, path, headers=None):
                connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    connection.request(method, path, headers=headers or {})
                    response = connection.getresponse()
                    return response.status, response.read()
                finally:
                    connection.close()
            try:
                self.assertIn(b"Sign in", request("GET", "/")[1])
                self.assertEqual(request("GET", "/api/status")[0], 401)
                self.assertEqual(request("GET", "/", auth)[0], 200)
                result = json.loads(request("GET", "/api/status", auth)[1])
                self.assertTrue(result["paused"])
                self.assertEqual(result["equity"], 100)
                self.assertEqual(request("POST", "/api/control/resume", auth)[0], 403)
                self.assertEqual(request("POST", "/api/control/live", action)[0], 403)
                self.assertEqual(request("POST", "/api/control/resume", action)[0], 200)
                for _ in range(10):
                    self.assertEqual(request("POST", "/api/control/step", action)[0], 200)
                result = json.loads(request("GET", "/api/status", auth)[1])
                self.assertGreater(result["trade_count"], 0)
                self.assertEqual(request("POST", "/api/control/pause", action)[0], 200)
                self.assertTrue(PhoneBot(state_dir=directory).status()["paused"])
            finally:
                server.shutdown()
                server.server_close()
                thread.join()


    def test_phone_form_login_and_expired_session(self):
        with tempfile.TemporaryDirectory() as directory:
            bot = PhoneBot(state_dir=directory)
            password = "local example + & : 密碼!"
            server = make_server(bot, password, 0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def request(method, path, headers=None, body=None, active=server):
                connection = http.client.HTTPConnection("127.0.0.1", active.server_port, timeout=5)
                try:
                    connection.request(method, path, body=body, headers=headers or {})
                    response = connection.getresponse()
                    return response.status, dict(response.getheaders()), response.read()
                finally:
                    connection.close()

            def login(user, secret, **extra):
                return request("POST", "/login", {"Content-Type": "application/x-www-form-urlencoded", **extra},
                               urlencode({"username": user, "password": secret}))

            try:
                status, headers, body = request("GET", "/")
                self.assertEqual(status, 200)
                self.assertIn(b'id="login-error" hidden', body)
                self.assertNotIn(password.encode(), body)
                for _ in range(3):
                    status, headers, body = request("GET", "/api/status")
                    self.assertEqual(status, 401)
                    self.assertNotIn("WWW-Authenticate", headers)
                status, headers, body = login("owner", "wrong password")
                self.assertEqual(status, 401)
                self.assertNotIn("WWW-Authenticate", headers)
                self.assertNotIn("Set-Cookie", headers)
                self.assertNotIn(b'id="login-error" hidden', body)
                self.assertEqual(login("wrong", password)[0], 401)
                self.assertEqual(login("owner", password, Origin="https://untrusted.invalid")[0], 403)
                self.assertEqual(request("GET", "/", {"Host": "untrusted.invalid"})[0], 403)

                status, headers, _ = login("owner", password, Origin=f"http://127.0.0.1:{server.server_port}")
                self.assertEqual(status, 303)
                self.assertEqual(headers["Location"], "/")
                self.assertIn("HttpOnly", headers["Set-Cookie"])
                self.assertIn("SameSite=Strict", headers["Set-Cookie"])
                cookie = headers["Set-Cookie"].split(";")[0]
                session = {"Cookie": cookie, "Authorization": "Basic stale-browser-credentials"}
                self.assertIn(b"Market scan", request("GET", "/", session)[2])
                self.assertEqual(request("GET", "/api/status", session)[0], 200)
                self.assertEqual(request("POST", "/api/control/resume", session)[0], 403)
                self.assertEqual(request("POST", "/api/control/resume", {**session, "X-Bot-Action": "1"})[0], 200)
                self.assertEqual(request("POST", "/api/control/live", {**session, "X-Bot-Action": "1"})[0], 403)
                self.assertEqual(request("GET", "/api/status", {"Cookie": cookie + "invalid"})[0], 401)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

            restarted = make_server(bot, password, server.server_port)
            worker = threading.Thread(target=restarted.serve_forever, daemon=True)
            worker.start()
            try:
                status, headers, _ = request("GET", "/api/status", session, active=restarted)
                self.assertEqual(status, 401)
                self.assertNotIn("WWW-Authenticate", headers)
                self.assertIn(b"Sign in", request("GET", "/", session, active=restarted)[2])
            finally:
                restarted.shutdown()
                restarted.server_close()
                worker.join()


if __name__ == "__main__":
    unittest.main()
