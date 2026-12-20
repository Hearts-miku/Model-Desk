import unittest, sys, pathlib

loader = unittest.TestLoader()
suite = loader.discover('tests')
stream = open('D:/AI models/data/lora-tool-development/worker-tests.log', 'w', encoding='utf-8')
runner = unittest.TextTestRunner(stream=stream, verbosity=2)
result = runner.run(suite)
stream.close()
sys.exit(0 if result.wasSuccessful() else 1)
