import datetime as dt, importlib.util, json, os, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def load_audit():
    spec = importlib.util.spec_from_file_location("audit_site", os.path.join(ROOT, "scripts", "audit_site.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class SiteBuild(unittest.TestCase):
    """Build the whole site from fixture data and run the same audit the workflow runs before publishing."""

    def test_full_build_passes_the_publish_audit(self):
        from ghintel import aggregator, site
        cfg = json.load(open(os.path.join(ROOT, "config", "config.json")))
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                os.makedirs("docs/data")
                today = dt.datetime.now(dt.timezone.utc).date()
                start = today - dt.timedelta(days=24)
                days = [(start + dt.timedelta(days=i)).isoformat() for i in range(21)]
                series = {"repos": {n: {"views": {d: [3 + i % 4, 2] for i, d in enumerate(days)},
                                        "clones": {d: [9, 1] for d in days}, "win": {"d": today.isoformat(), "vc": 20, "vu": 9, "cc": 50, "cu": 4}}
                                    for n in ("tool-a", "tool-b")}}
                json.dump(series, open("docs/data/series.json", "w"))
                meta = lambda n: {"id": n, "name": n, "url": f"https://github.com/u/{n}", "desc": "A useful description for the tool " + n,
                                  "topics": ["python", "automation"], "lang": "Python", "license": "MIT", "homepage": "", "stars": 2, "forks": 0,
                                  "watchers": 2, "issues": 0, "pushed": today.isoformat(), "created": days[0], "size": 1, "fork": False,
                                  "archived": False, "pages": False, "branch": "main"}
                json.dump([meta("tool-a"), meta("tool-b")], open("docs/data/repos.json", "w"))
                json.dump({"login": "u", "name": "Acme", "url": "https://github.com/u", "avatar": "https://a.example/x.png", "company": None,
                           "bio": None, "location": None, "followers": 1, "public_repos": 2, "created": "2020-01-01", "tagline": "We build tools.",
                           "links": [{"url": "https://acme.example", "label": "acme.example", "provider": None, "kind": "website", "source": "profile"}],
                           "featured": []}, open("docs/data/profile.json", "w"))
                json.dump({d: [2, 4, 0, 4, 0] for d in days[-3:]}, open("docs/data/totals_history.json", "w"))
                json.dump({"by_date": {}, "repos": {}}, open("docs/data/sources.json", "w"))
                json.dump({"last_run": today.isoformat() + "T02:00:00+00:00", "partial": False, "errors": []}, open("docs/data/health.json", "w"))
                aggregator.build_summary(cfg)
                site.build_all(cfg)
                for f in ("index.html", "sitemap.xml", "robots.txt", "llms.txt", "feed.xml", "sw.js", "faq/index.html", "optimizer/index.html"):
                    self.assertTrue(os.path.exists(os.path.join("docs", f)), f)
                n, errs = load_audit().audit("docs", cfg["site_url"])
                self.assertGreaterEqual(n, 12)
                self.assertEqual(errs, [])
                self.assertTrue(any(os.scandir("docs/reports")), "weekly report pages are generated")
            finally:
                os.chdir(cwd)

    def test_audit_catches_real_problems(self):
        audit = load_audit()
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "data"))
            for f in ("summary.json", "repos.json", "series.json", "sources.json"):
                open(os.path.join(tmp, "data", f), "w").write(json.dumps({"repos": [{"x": 1}], "totals": {"repos": 1}}) if f == "summary.json" else "{}")
            open(os.path.join(tmp, "sitemap.xml"), "w").write("<urlset></urlset>")
            bad = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>T</title><meta name="description" content="short"></head>'
                   '<body><h1>A</h1><h3>Skipped level</h3><div id="x"></div><div id="x"></div><a href="https://s.test/missing/">x</a></body></html>')
            open(os.path.join(tmp, "index.html"), "w").write(bad)
            n, errs = audit.audit(tmp, "https://s.test/")
            text = " | ".join(errs)
            for needle in ("duplicate id x", "heading level jumps", "broken internal link", "description length"):
                self.assertIn(needle, text)


class ProfileParsing(unittest.TestCase):
    def test_links_come_only_from_the_profile_and_are_classified(self):
        from ghintel import profile

        class GH:
            def get(self, path, params=None):
                if path.endswith("/social_accounts"):
                    return [{"url": "https://www.linkedin.com/in/acme"}], None
                return {"login": "u", "name": "Acme", "blog": "acme.example", "twitter_username": None, "company": "Acme AI", "bio": "b",
                        "location": None, "avatar_url": "https://a/x.png", "html_url": "https://github.com/u", "followers": 3,
                        "public_repos": 5, "created_at": "2020-01-01T00:00:00Z"}, None

            def text(self, path):
                return ("# Hi\n\nWe build open-source automation tools for teams.\n\n[YouTube](https://youtube.com/@acme) "
                        "[Project](https://github.com/u/cool-tool) ![badge](https://img.shields.io/x.svg) https://github.com/u/u/x")
        p = profile.fetch_profile(GH(), "u")
        kinds = {l["label"]: l["kind"] for l in p["links"]}
        self.assertEqual(kinds["acme.example"], "website")
        self.assertEqual(kinds["LinkedIn"], "social")
        self.assertEqual(kinds["YouTube"], "social")
        self.assertEqual([f["repo"] for f in p["featured"]], ["cool-tool"])
        self.assertTrue(all("shields.io" not in l["url"] for l in p["links"]))
        self.assertTrue(p["tagline"].startswith("We build open-source"))


class AlertHousekeeping(unittest.TestCase):
    def test_close_stale_alerts_closes_only_old_alert_issues(self):
        from ghintel import notify
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=20)).isoformat().replace("+00:00", "Z")
        new = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)).isoformat().replace("+00:00", "Z")
        calls = []

        class Resp:
            def __init__(self, data): self.data = data
            def read(self): return json.dumps(self.data).encode()

        def fake_urlopen(req, timeout=30):
            calls.append((req.get_method(), req.full_url))
            if req.get_method() == "GET":
                return Resp([{"number": 1, "created_at": old}, {"number": 2, "created_at": new},
                             {"number": 3, "created_at": old, "pull_request": {}}])
            return Resp({})
        with mock.patch.dict(os.environ, {"GH_PAT": "t"}), mock.patch("urllib.request.urlopen", fake_urlopen):
            self.assertEqual(notify.close_stale_alerts("o/r", 14), 1)
        self.assertEqual([c for c in calls if c[0] == "PATCH"], [("PATCH", "https://api.github.com/repos/o/r/issues/1")])


class ActivityThread(unittest.TestCase):
    def run_thread(self, label_hits, title_hits):
        from ghintel import notify
        calls = []

        class Resp:
            def __init__(self, data): self.data = data
            def read(self): return json.dumps(self.data).encode()

        def fake_urlopen(req, timeout=30):
            url, method = req.full_url, req.get_method()
            calls.append((method, url))
            if method == "GET" and "labels=activity-log" in url: return Resp(label_hits)
            if method == "GET": return Resp(title_hits)
            if method == "POST" and url.endswith("/issues"): return Resp({"number": 99})
            return Resp({})
        with mock.patch.dict(os.environ, {"GH_PAT": "t"}), mock.patch("urllib.request.urlopen", fake_urlopen):
            ok = notify.thread("o/r", "Weekly report", "details")
        return ok, calls

    def test_posts_a_comment_on_the_existing_thread(self):
        ok, calls = self.run_thread([{"number": 5, "title": "Dashboard activity log"}], [])
        self.assertTrue(ok)
        self.assertIn(("POST", "https://api.github.com/repos/o/r/issues/5/comments"), calls)
        self.assertNotIn(("POST", "https://api.github.com/repos/o/r/issues"), calls)

    def test_finds_the_thread_by_title_when_the_label_query_lags_instead_of_creating_a_duplicate(self):
        ok, calls = self.run_thread([], [{"number": 7, "title": "Dashboard activity log"}, {"number": 8, "title": "Other"}])
        self.assertTrue(ok)
        self.assertNotIn(("POST", "https://api.github.com/repos/o/r/issues"), calls)
        self.assertIn(("POST", "https://api.github.com/repos/o/r/issues/7/comments"), calls)

    def test_creates_the_thread_once_when_it_does_not_exist(self):
        ok, calls = self.run_thread([], [])
        self.assertIn(("POST", "https://api.github.com/repos/o/r/issues"), calls)
        self.assertIn(("POST", "https://api.github.com/repos/o/r/issues/99/comments"), calls)


if __name__ == "__main__":
    unittest.main()
