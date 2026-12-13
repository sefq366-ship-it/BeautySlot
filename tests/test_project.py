import os, tempfile, unittest, sqlite3

class ProjectTests(unittest.TestCase):
    def test_required_files_exist(self):
        root = os.path.dirname(os.path.dirname(__file__))
        for path in ["main.py", "requirements.txt", "Dockerfile", "app/api.py", "app/bot.py", "app/db.py", "static/index.html", "static/app.js"]:
            self.assertTrue(os.path.isfile(os.path.join(root, path)), path)

    def test_sqlite_schema_initializes(self):
        root = os.path.dirname(os.path.dirname(__file__))
        with open(os.path.join(root, "app/db.py"), encoding="utf-8") as handle:
            source = handle.read()
        schema = source.split("SCHEMA = '''", 1)[1].split("'''", 1)[0]
        with tempfile.NamedTemporaryFile(suffix=".db") as f:
            db = sqlite3.connect(f.name)
            db.executescript(schema)
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"users", "clients", "services", "appointments", "payments", "tickets", "beta_feedback"}.issubset(tables))
            db.close()

if __name__ == '__main__': unittest.main()
