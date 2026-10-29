import unittest
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

class TestJobLensApp(unittest.TestCase):
    def test_health(self):
        response = client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "project": "JobLens"})

    def test_root(self):
        response = client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("JobLens", response.text)

if __name__ == '__main__':
    unittest.main()
