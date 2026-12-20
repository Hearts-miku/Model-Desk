import os
import unittest
from pathlib import Path

# Import the function from the training module
import sys
sys.path.append(str(Path(__file__).resolve().parents[2] / 'tools' / 'lora-studio'))
from training import resolve_python_executable

# Import server and jobs to check shared reference
import server
import jobs

class ResolvePythonTest(unittest.TestCase):
    def setUp(self):
        # Preserve original environment
        self._orig_env = os.environ.copy()

    def tearDown(self):
        # Restore environment
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_explicit_path(self):
        self.assertEqual(
            resolve_python_executable('C:/custom/python.exe'),
            'C:/custom/python.exe'
        )

    def test_env_override(self):
        os.environ.pop('LORA_STUDIO_PYTHON', None)
        os.environ['LORA_STUDIO_PYTHON'] = 'C:/env/python.exe'
        self.assertEqual(resolve_python_executable(None), 'C:/env/python.exe')

    def test_fallback_path(self):
        os.environ.pop('LORA_STUDIO_PYTHON', None)
        # Ensure no workspace override influences the path
        os.environ.pop('LORA_STUDIO_WORKSPACE', None)
        result = resolve_python_executable()
        # The result should end with the expected relative location
        self.assertTrue(result.replace('\\', '/').endswith('tools/lora-studio/env/Scripts/python.exe'))

    def test_shared_reference(self):
        # server and jobs should use the same resolve function from training
        self.assertEqual(server.training.resolve_python_executable.__code__.co_code, resolve_python_executable.__code__.co_code)
        self.assertEqual(jobs.training.resolve_python_executable.__code__.co_code, resolve_python_executable.__code__.co_code)

if __name__ == '__main__':
    unittest.main()
