import base64
import http.client
import json
import tempfile
import threading
import unittest
from phone import PhoneBot, make_server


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
                self.assertEqual(request("GET", "/")[0], 401)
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


if __name__ == "__main__":
    unittest.main()
