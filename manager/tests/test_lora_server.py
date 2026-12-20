import unittest
import threading
import urllib.request
import json
import sys
from pathlib import Path

# Add the lora-studio directory to sys.path
LORA_STUDIO_PATH = Path('tools/lora-studio')
if str(LORA_STUDIO_PATH) not in sys.path:
    sys.path.insert(0, str(LORA_STUDIO_PATH))

from server import LoRAHandler, WORKSPACE_ROOT
from http.server import HTTPServer

class LoRAServerHealthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Bind to an OS-assigned free port
        cls.httpd = HTTPServer(('127.0.0.1', 0), LoRAHandler)
        # Set static_dir to current directory (not used for /health)
        LoRAHandler.static_dir = Path('.')
        cls.port = cls.httpd.server_address[1]
        # Run server in background thread
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.thread.join()

    def test_health_endpoint_returns_service_and_workspace(self):
        url = f'http://127.0.0.1:{self.port}/health'
        req = urllib.request.Request(url, method='GET')
        # Host header must match expected format
        req.add_header('Host', f'127.0.0.1:{self.port}')
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.load(resp)
        self.assertEqual(data.get('status'), 'ok')
        self.assertEqual(data.get('service'), 'lora-studio')
        self.assertEqual(data.get('workspace'), str(WORKSPACE_ROOT))

if __name__ == '__main__':
    unittest.main()
