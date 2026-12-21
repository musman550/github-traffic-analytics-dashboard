import datetime as dt, json, os, tempfile, unittest
from unittest import mock
from ghintel.ai.router import AllFailed, Router, extract_json
from ghintel.optimizer import apply as A, evaluate as E, generate as G, select as S

OCFG = {"enabled": True, "max_repos_per_run": 10, "cooldown_days": 21, "evaluate_after_days": 14, "min_baseline_views": 20,
        "drop_threshold": 0.3, "auto_merge_days": 3, "readme_declined_cooldown_days": 90,
        "exclude": ["profile-repo"], "generated_prefixes": ["bot-"], "generated_readme": False,
        "description_policy": "improve_if_weak", "max_topics": 12, "min_readme_chars": 0, "max_readme_prs_per_run": 4, "generator_markers": ["<!-- keywords:"], "branch_prefix": "auto-seo/",
        "block_start": "<!-- AUTO-SEO:START -->", "block_end": "<!-- AUTO-SEO:END -->", "use_judge": True}
CFG = {"optimizer": OCFG, "ai": {"no_throttle": True, "anon_enabled": False, "order": ["groq", "cerebras", "mistral", "gemini"]}, "min_rate_remaining": 10,
       "site_url": "https://x.test/", "repo_full_name": "o/r"}
README = ("# Weather Bot\n\nA small Python service that posts daily weather summaries to Telegram using the OpenWeather API. "
          "It runs with Docker and supports 3 cities.\n\n## Usage\n\nSet your Telegram bot token first, then run `docker compose up`.\n")
CTX = {"name": "weather-bot", "full": "o/weather-bot", "desc": "", "topics": ["python"], "lang": "Python", "files": ["Dockerfile", "README.md"],
       "readme": README, "readme_raw": README, "has_readme": True, "branch": "main"}
GOOD = {"description": "Python weather bot that posts daily summaries to Telegram", "topics": ["telegram-bot", "docker", "weather"],
        "summary": "A Python service that posts daily weather summaries to Telegram.", "faq": [{"q": "How do I run it?", "a": "Run docker compose up."}]}


def resp(obj):
    return 200, {}, {"choices": [{"message": {"content": json.dumps(obj)}}]}


class FakeHTTP:
    def __init__(self, script):
        self.script, self.calls = script, []

    def __call__(self, method, url, headers, body=None, timeout=45):
        host = url.split("/")[2]
        self.calls.append((host, (body or {}).get("model"), "response_format" in (body or {})))
        r = self.script[host]
        r = r.pop(0) if isinstance(r, list) else r
        return r(body) if callable(r) else r


class RouterTests(unittest.TestCase):
    def router(self, script, env=None, cfg=None):
        env = {"GROQ_API_KEY": "k", "CEREBRAS_API_KEY": "k", "MISTRAL_API_KEY": "k"} if env is None else env
        self.h = FakeHTTP(script)
        return Router(cfg or CFG, {}, {}, http=self.h, env=env, sleep=lambda s: None)

    def test_falls_through_rate_limit_then_bad_json_to_working_provider(self):
        r = self.router({"api.groq.com": (429, {"Retry-After": "30"}, {"error": "slow down"}),
                         "api.cerebras.ai": (200, {}, {"choices": [{"message": {"content": "sorry, no JSON"}}]}),
                         "api.mistral.ai": resp(GOOD)})
        out, meta = r.chat_json("t", "s", "u", required=("description",))
        self.assertEqual(meta["provider"], "mistral")
        st = r.status()
        self.assertTrue(next(p for p in st if p["name"] == "groq")["cooldown"])
        self.assertGreaterEqual(next(p for p in st if p["name"] == "cerebras")["bad"], 1)

    def test_cache_and_persisted_cooldown(self):
        r = self.router({"api.groq.com": resp(GOOD)}, env={"GROQ_API_KEY": "k"})
        r.chat_json("t", "s", "u")
        n = len(self.h.calls)
        _, meta = r.chat_json("t", "s", "u")
        self.assertTrue(meta["cached"])
        self.assertEqual(len(self.h.calls), n)

    def test_no_keys_means_all_failed_and_closed_models_excluded(self):
        with self.assertRaises(AllFailed):
            self.router({}, env={}).chat_json("t", "s", "u")
        r = self.router({"generativelanguage.googleapis.com": resp(GOOD)}, env={"GEMINI_API_KEY": "k"})
        with self.assertRaises(AllFailed):  # closed model provider is off by default
            r.chat_json("t", "s", "u")

    def test_auth_failure_disables_provider_for_run(self):
        r = self.router({"api.groq.com": (401, {}, {"error": "bad key"}), "api.cerebras.ai": resp(GOOD)})
        _, meta = r.chat_json("t", "s", "u")
        self.assertEqual(meta["provider"], "cerebras")
        self.assertIn("groq", r.dead)

    def test_json_mode_rejection_retries_without_it(self):
        def groq(body):
            return (400, {}, {"error": "response_format json not supported"}) if "response_format" in body else resp(GOOD)
        r = self.router({"api.groq.com": groq}, env={"GROQ_API_KEY": "k"})
        _, meta = r.chat_json("t", "s", "u")
        self.assertEqual(meta["provider"], "groq")
        self.assertFalse(r._st("groq")["json_ok"])

    def test_daily_cap_skips_provider(self):
        cfg = {**CFG, "ai": {**CFG["ai"], "providers": {"groq": {"daily": 1}}}}
        r = self.router({"api.groq.com": resp(GOOD), "api.cerebras.ai": resp(GOOD)}, cfg=cfg)
        r.chat_json("a", "s", "u1")
        _, meta = r.chat_json("b", "s", "u2")
        self.assertEqual(meta["provider"], "cerebras")

    def test_extract_json_tolerates_fences_and_chatter(self):
        self.assertEqual(extract_json("```json\n{\"a\": 1}\n```"), {"a": 1})
        self.assertEqual(extract_json("Sure! {\"a\": 2} hope it helps"), {"a": 2})
        self.assertIsNone(extract_json("no json here"))


class ValidationTests(unittest.TestCase):
    def test_good_proposal_passes(self):
        G.validate(dict(GOOD), CTX)

    def test_rejects_hype_ungrounded_topics_bad_length_and_invented_numbers(self):
        for bad in ({**GOOD, "description": "The best ultimate weather bot ever made, guaranteed to work"},
                    {**GOOD, "topics": ["blockchain"]},
                    {**GOOD, "description": "short"},
                    {**GOOD, "faq": [{"q": "How many cities?", "a": "It supports 250 cities worldwide."}]},
                    {**GOOD, "summary": "See https://evil.example for more"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                G.validate(bad, CTX)

    def test_rules_fallback_is_grounded_and_improves_weak_description(self):
        p = G.rule_proposal(CTX)
        G.validate(p, CTX)
        self.assertIn("telegram-bot", p["topics"])
        self.assertIn("docker", p["topics"])
        self.assertTrue(p.get("description", "").startswith("A small Python service"))
        self.assertNotIn("python", p["topics"])  # already present

    def test_sanitize_keeps_valid_parts_and_drops_invalid_ones(self):
        mixed = {**GOOD, "topics": ["telegram-bot", "blockchain", "docker"], "summary": "The best ultimate bot ever, guaranteed",
                 "faq": [GOOD["faq"][0], {"q": "How many cities?", "a": "It supports 250 cities worldwide."}]}
        clean, dropped = G.sanitize(mixed, CTX)
        self.assertEqual(clean["topics"], ["telegram-bot", "docker"])
        self.assertEqual(clean["summary"], "")
        self.assertEqual(len(clean["faq"]), 1)
        self.assertEqual(clean["description"], GOOD["description"])
        self.assertGreaterEqual(len(dropped), 3)
        with self.assertRaises(ValueError):
            G.require_value(G.sanitize({"description": "x", "topics": ["blockchain"]}, CTX)[0])

    def test_propose_uses_rules_when_ai_unavailable_and_when_judge_rejects(self):
        r = Router(CFG, {}, {}, http=FakeHTTP({}), env={}, sleep=lambda s: None)
        p, notes = G.propose(r, CTX, True)
        self.assertEqual(p["source"], "rules")
        h = FakeHTTP({"api.groq.com": [resp(GOOD), resp({"score": 1, "unsupported": ["claims Telegram"]})]})
        r2 = Router(CFG, {}, {}, http=h, env={"GROQ_API_KEY": "k"}, sleep=lambda s: None)
        p2, n2 = G.propose(r2, CTX, True)
        self.assertEqual(p2["source"], "rules")
        self.assertTrue(any("judge score 1" in n for n in n2))

    def test_judge_score_three_keeps_description_but_drops_summary_and_faq(self):
        h = FakeHTTP({"api.groq.com": [resp(GOOD), resp({"score": 3, "unsupported": []})]})
        r = Router(CFG, {}, {}, http=h, env={"GROQ_API_KEY": "k"}, sleep=lambda s: None)
        p, n = G.propose(r, CTX, True)
        self.assertTrue(p["source"].startswith("ai:"))
        self.assertEqual((p["summary"], p["faq"]), ("", []))
        self.assertTrue(p["description"])

    def test_judge_prefers_a_different_model_on_the_same_provider(self):
        used = []

        def groq(body):
            used.append(body["model"])
            return resp(GOOD) if len(used) == 1 else resp({"score": 5, "unsupported": []})
        r = Router(CFG, {}, {}, http=FakeHTTP({"api.groq.com": groq}), env={"GROQ_API_KEY": "k"}, sleep=lambda s: None)
        G.propose(r, CTX, True)
        self.assertEqual(used[0], "openai/gpt-oss-120b")
        self.assertNotEqual(used[1], used[0])


class RuleQualityTests(unittest.TestCase):
    NEWS = ("# Some AI News Item\n\n> Curated, written, and published by **Acme AI**.\n\n## Overview\n\n"
            "This week, Copilot comes to JetBrains and Xcode with updates for pull requests, settings, and agent sessions across teams. More follows.\n")

    def test_boilerplate_is_skipped_and_overview_preferred(self):
        d = G.first_sentence(self.NEWS)
        self.assertTrue(d.startswith("This week, Copilot comes to JetBrains and Xcode"), d)
        self.assertNotIn("Curated", d)
        self.assertLessEqual(len(d), 160)

    def test_normalize_unescapes_quotes_from_model_output(self):
        out = G._normalize({"description": "x", "topics": [], "summary": "Use TARGET=\\\"a\\\"", "faq": [{"q": "Q?", "a": "Set X=\\\"b\\\"."}]}, True)
        self.assertEqual(out["summary"], 'Use TARGET="a"')
        self.assertEqual(out["faq"][0]["a"], 'Set X="b".')

    def test_cut_happens_at_natural_boundary(self):
        s = "MCP server for Musfiraai, request free custom tools, automations, AI agents, and n8n workflows directly from Claude Desktop, Claude Code, or any compatible client"
        out = G.smart_cut(s, 160)
        self.assertLessEqual(len(out), 160)
        self.assertFalse(out.endswith((" or any", " or", ",")))
        self.assertEqual(G.smart_cut("short text", 160), "short text")

    def test_weak_topics_need_repeated_evidence(self):
        ctx = {**CTX, "readme": "# X\n\nA tool. Subscribe on YouTube once.\n", "readme_raw": "", "topics": [], "name": "x-tool"}
        self.assertNotIn("youtube", G.rule_proposal(ctx)["topics"])

    def test_junk_topics_removed_real_topics_kept(self):
        ctx = {**CTX, "topics": ["a", "of", "5", "ollama", "n8n"], "desc": "A decent description that is already good enough here."}
        ch = A.metadata_changes(ctx, {"topics": []}, [], OCFG)
        self.assertEqual(ch["topics"]["after"], ["ollama", "n8n"])
        self.assertEqual(ch["topics"]["removed"], ["a", "of", "5"])


class ApplyTests(unittest.TestCase):
    def test_block_is_idempotent_and_preserves_original(self):
        block = OCFG["block_start"] + "\n> **Summary:** x\n" + OCFG["block_end"]
        once = A.upsert_block(README, block, OCFG["block_start"], OCFG["block_end"])
        twice = A.upsert_block(once, block, OCFG["block_start"], OCFG["block_end"])
        self.assertEqual(once, twice)
        self.assertTrue(once.index("A small Python service") < once.index(OCFG["block_start"]) < once.index("## Usage"))  # after the intro, before the first section
        self.assertTrue(once.startswith("# Weather Bot\n\nA small Python service"))
        self.assertIn("then run `docker compose up`.", once)
        newer = block.replace("x", "y")
        self.assertEqual(A.upsert_block(once, newer, OCFG["block_start"], OCFG["block_end"]).count(OCFG["block_start"]), 1)

    def test_block_goes_last_when_there_are_no_sections(self):
        flat = "# Tiny\n\nOne paragraph only.\n"
        out = A.upsert_block(flat, "<!-- AUTO-SEO:START -->\nx\n<!-- AUTO-SEO:END -->", OCFG["block_start"], OCFG["block_end"])
        self.assertTrue(out.startswith("# Tiny\n\nOne paragraph only.") and out.rstrip().endswith("<!-- AUTO-SEO:END -->"))

    def test_topics_are_only_added_never_removed_and_capped(self):
        self.assertEqual(A.merge_topics(["a", "b"], ["b", "c"], 12), ["a", "b", "c"])
        self.assertEqual(len(A.merge_topics([str(i) for i in range(11)], ["x", "y", "z"], 12)), 12)
        ch = A.metadata_changes({**CTX, "desc": "A decent description that is already good enough here."}, GOOD, ["docker"], OCFG)
        self.assertNotIn("description", ch)  # good descriptions are left alone
        self.assertEqual(ch["topics"]["after"], ["python", "docker"])

    def test_block_needs_real_content(self):
        self.assertEqual(A.build_block(CTX, {"summary": "", "faq": []}, ["a"], [], "", OCFG, "https://x.test/"), "")


class SelectEvaluateTests(unittest.TestCase):
    def repo(self, name, score=50, tier="mid", v30=0, fork=False):
        return {"name": name, "audit": {"score": score}, "tier": tier, "v30": v30, "fork": fork, "archived": False}

    def test_exclusions_cooldown_and_priority(self):
        today = dt.date(2026, 11, 20)
        repos = [self.repo("profile-repo"), self.repo("tool-a", 10), self.repo("bot-news", 10), self.repo("tool-b", 90), self.repo("fork", 0, fork=True), self.repo("tool-c", 10)]
        log = [{"repo": "tool-c", "mode": "live", "date": "2026-11-10"}, {"repo": "tool-b", "mode": "dry", "date": "2026-11-19"}]
        names = [n for _, n, _, _ in S.select({"optimizer": OCFG}, repos, log, today)]
        self.assertNotIn("profile-repo", names)
        self.assertNotIn("fork", names)
        self.assertNotIn("tool-c", names)  # touched 10 days ago (live) -> cooling down
        self.assertIn("tool-b", names)     # dry runs do not start a cooldown
        self.assertLess(names.index("tool-a"), names.index("bot-news"))  # product outranks generated
        self.assertEqual(S.classify("bot-news", OCFG), "generated")

    def test_rule_only_work_is_revisited_sooner_than_ai_work(self):
        today = dt.date(2026, 11, 20)
        repos = [self.repo("tool-a", 10), self.repo("tool-b", 10)]
        log = [{"repo": "tool-a", "mode": "live", "date": "2026-11-15", "source": "rules"},
               {"repo": "tool-b", "mode": "live", "date": "2026-11-15", "source": "ai:groq:x"}]
        names = [n for _, n, _, _ in S.select({"optimizer": {**OCFG, "rules_cooldown_days": 3}}, repos, log, today)]
        self.assertEqual(names, ["tool-a"])

    def test_rollback_only_with_clear_drop_and_enough_traffic(self):
        class GW:
            def __init__(s): s.sent = []
            def send(s, m, p, b=None): s.sent.append((m, p, b)); return 200, {}
        d0 = dt.date(2026, 11, 1)
        series = {"drop": {"views": {}}, "quiet": {"views": {}}, "fine": {"views": {}}}
        for i in range(1, 15):
            series["drop"]["views"][(d0 - dt.timedelta(days=i)).isoformat()] = [10, 1]
            series["fine"]["views"][(d0 - dt.timedelta(days=i)).isoformat()] = [10, 1]
            series["fine"]["views"][(d0 + dt.timedelta(days=i)).isoformat()] = [10, 1]
            series["quiet"]["views"][(d0 - dt.timedelta(days=i)).isoformat()] = [1, 1]
        mk = lambda n: {"repo": n, "owner": "o", "mode": "live", "status": "applied", "date": d0.isoformat(),
                        "changes": {"description": {"before": "old", "after": "new"}, "topics": {"before": ["a"], "after": ["a", "b"]}}}
        log = [mk("drop"), mk("quiet"), mk("fine")]
        gw = GW()
        E.evaluate_changes(gw, log, series, OCFG, dt.date(2026, 11, 20))
        by = {e["repo"]: e["status"] for e in log}
        self.assertEqual(by, {"drop": "reverted", "quiet": "kept", "fine": "kept"})
        self.assertEqual([(m, p) for m, p, _ in gw.sent], [("PATCH", "/repos/o/drop"), ("PUT", "/repos/o/drop/topics")])
        self.assertEqual(gw.sent[0][2], {"description": "old"})

    def test_pr_follow_up_merge_and_decline(self):
        class GW:
            def __init__(s, data): s.data, s.sent = data, []
            def get(s, path, params=None): return s.data[path], None
            def send(s, m, p, b=None): s.sent.append((m, p)); return 200, {}
        log = [{"repo": "a", "mode": "live", "readme": {"repo": "o/a", "number": 1, "status": "pending", "opened": "2026-11-10"}},
               {"repo": "b", "mode": "live", "readme": {"repo": "o/b", "number": 2, "status": "pending", "opened": "2026-11-10"}},
               {"repo": "c", "mode": "live", "readme": {"repo": "o/c", "number": 3, "status": "pending", "opened": "2026-11-19"}}]
        gw = GW({"/repos/o/a/pulls/1": {"state": "open", "mergeable": True}, "/repos/o/b/pulls/2": {"state": "closed", "merged": False},
                 "/repos/o/c/pulls/3": {"state": "open", "mergeable": True}})
        E.refresh_prs(gw, log, OCFG, dt.date(2026, 11, 20))
        self.assertEqual([e["readme"]["status"] for e in log], ["merged", "declined", "pending"])
        self.assertEqual(gw.sent, [("PUT", "/repos/o/a/pulls/1/merge")])
        self.assertTrue(S.readme_declined([{"repo": "b", "mode": "live", "date": "2026-11-10", "readme": log[1]["readme"]}], "b", dt.date(2026, 11, 20), 90))


class FakeGH:
    def __init__(self, *a, **k):
        FakeGH.sent = []
        self.calls, self.remaining = 0, 4000

    def get(self, path, params=None, retries=3):
        self.calls += 1
        if path.endswith("/contents/"):
            return [{"name": "Dockerfile"}, {"name": "README.md"}], None
        if path.endswith("/readme"):
            return {"path": "README.md", "sha": "blob1"}, None
        if "/git/ref/heads/" in path:
            return {"object": {"sha": "sha1"}}, None
        if path == "/search/repositories":
            return {"total_count": 1200}, None
        return None, None

    def text(self, path, accept=None):
        return README

    def send(self, method, path, body=None, retries=2):
        FakeGH.sent.append((method, path, body))
        if path.endswith("/pulls"):
            return 201, {"number": 7, "html_url": "https://github.com/o/weather-bot/pull/7"}
        return 200 if method != "POST" else 201, {}


class RunIntegration(unittest.TestCase):
    def setUp(self):
        self.cwd = os.getcwd()
        self.tmp = tempfile.TemporaryDirectory()
        os.chdir(self.tmp.name)
        os.makedirs("docs/data")
        meta = lambda n, d: {"id": n, "name": n, "url": f"https://github.com/o/{n}", "desc": d, "topics": ["python"] if n == "weather-bot" else [],
                             "lang": "Python", "license": None, "homepage": "", "stars": 0, "forks": 0, "pushed": "2026-11-10", "created": "2026-10-01",
                             "fork": False, "archived": False, "branch": "main", "size": 1, "issues": 0, "watchers": 0}
        rep = lambda n: {"name": n, "url": f"https://github.com/o/{n}", "desc": "", "topics": ["python"], "fork": False, "archived": False,
                         "audit": {"score": 20}, "tier": "mid", "v30": 0}
        json.dump([meta("weather-bot", ""), meta("profile-repo", "x")], open("docs/data/repos.json", "w"))
        json.dump({"repos": [rep("weather-bot"), rep("profile-repo")]}, open("docs/data/summary.json", "w"))
        json.dump({"login": "o", "links": [{"url": "https://site.test", "kind": "website"}]}, open("docs/data/profile.json", "w"))
        json.dump({"repos": {}}, open("docs/data/series.json", "w"))
        os.environ.update({"GROQ_API_KEY": "k", "GHINTEL_TODAY": "2026-11-20"})

    def tearDown(self):
        os.chdir(self.cwd)
        for k in ("GROQ_API_KEY", "GHINTEL_TODAY"):
            os.environ.pop(k, None)
        self.tmp.cleanup()

    def run_opt(self, dry):
        from ghintel.optimizer import run as R
        h = FakeHTTP({"api.groq.com": [resp(GOOD), resp({"score": 5, "unsupported": []})]})
        cfg = json.loads(json.dumps(CFG)); cfg["ai"]["order"] = ["groq"]
        with mock.patch.object(R, "GH", FakeGH), mock.patch("ghintel.ai.router.http_json", h), mock.patch("time.sleep", lambda s: None):
            return R.run(cfg, dry=dry), h

    def test_dry_run_changes_nothing_but_logs_a_proposal(self):
        counts, _ = self.run_opt(True)
        self.assertEqual(FakeGH.sent, [])
        log = json.load(open("docs/data/optimizer_log.json"))
        self.assertEqual([e["repo"] for e in log], ["weather-bot"])  # excluded repo never touched
        self.assertEqual(log[0]["status"], "dry_run")
        self.assertIn("telegram-bot", log[0]["changes"]["topics"]["after"])
        self.assertTrue(log[0]["readme"]["preview"].startswith("<!-- AUTO-SEO:START -->"))

    def test_live_run_updates_metadata_opens_pr_and_logs(self):
        counts, _ = self.run_opt(False)
        methods = [(m, p) for m, p, _ in FakeGH.sent]
        self.assertIn(("PATCH", "/repos/o/weather-bot"), methods)
        topics_call = next(b for m, p, b in FakeGH.sent if p.endswith("/topics"))
        self.assertEqual(topics_call["names"][0], "python")  # existing topic kept, new ones appended
        self.assertIn(("POST", "/repos/o/weather-bot/git/refs"), methods)
        self.assertIn(("POST", "/repos/o/weather-bot/pulls"), methods)
        self.assertFalse(any("profile-repo" in p for _, p, _ in FakeGH.sent))
        log = json.load(open("docs/data/optimizer_log.json"))
        self.assertEqual(log[0]["status"], "applied")
        self.assertEqual(log[0]["readme"]["status"], "pending")
        self.assertEqual(json.load(open("docs/data/optimizer_state.json"))["mode"], "live")
        self.assertTrue(os.path.exists("docs/data/ai_state.json"))


if __name__ == "__main__":
    unittest.main()


class AnonProviders(unittest.TestCase):
    def test_keyless_provider_works_without_authorization_header_and_with_discovery(self):
        seen = []

        def http(method, url, headers, body=None, timeout=45):
            seen.append((method, url, "Authorization" in headers))
            if url.endswith("/models"):
                return 200, {}, {"data": [{"id": "Meta-Llama-3_3-70B-Instruct"}, {"id": "bge-multilingual-gemma2"}, {"id": "gpt-4o"}]}
            return resp(GOOD)
        cfg = {**CFG, "ai": {**CFG["ai"], "order": ["ovhcloud"], "anon_enabled": True}}
        r = Router(cfg, {}, {}, http=http, env={}, sleep=lambda s: None)
        _, meta = r.chat_json("t", "s", "u")
        self.assertEqual(meta["provider"], "ovhcloud")
        self.assertEqual(meta["model"], "Meta-Llama-3_3-70B-Instruct")
        self.assertFalse(any(a for _, _, a in seen))


class RouterRobustness(unittest.TestCase):
    def test_plain_text_ok_stub_benches_provider_immediately(self):
        calls = []

        def stub(body):
            calls.append(body["model"])
            return 200, {}, "OK\r\n"
        r = Router(CFG, {}, {}, http=FakeHTTP({"api.groq.com": stub, "api.cerebras.ai": resp(GOOD)}),
                   env={"GROQ_API_KEY": "k", "CEREBRAS_API_KEY": "k"}, sleep=lambda s: None)
        _, meta = r.chat_json("t", "s", "u")
        self.assertEqual(meta["provider"], "cerebras")
        self.assertEqual(len(calls), 1)  # did not waste a second call on the stub
        self.assertTrue(next(p for p in r.status() if p["name"] == "groq")["cooldown"])

    def test_empty_200_reply_tries_next_model_instead_of_benching_provider(self):
        calls = []

        def groq(body):
            calls.append(body["model"])
            if body["model"] == "openai/gpt-oss-120b":
                return 200, {}, {"choices": [{"message": {"content": None}, "finish_reason": "length"}]}
            return resp(GOOD)
        h = FakeHTTP({"api.groq.com": groq})
        r = Router(CFG, {}, {}, http=h, env={"GROQ_API_KEY": "k"}, sleep=lambda s: None)
        _, meta = r.chat_json("t", "s", "u")
        self.assertEqual(meta["provider"], "groq")
        self.assertEqual(calls[:2], ["openai/gpt-oss-120b", "llama-3.3-70b-versatile"])
        self.assertFalse(r.status()[0]["cooldown"])

    def test_error_body_snippet_is_kept_for_diagnosis(self):
        h = FakeHTTP({"api.groq.com": (500, {}, {"error": "upstream exploded"})})
        r = Router(CFG, {}, {}, http=h, env={"GROQ_API_KEY": "k"}, sleep=lambda s: None)
        with self.assertRaises(AllFailed):
            r.chat_json("t", "s", "u")
        self.assertIn("upstream exploded", r.status()[0]["last_error"])

    def test_probe_reports_each_provider(self):
        from ghintel.ai import probe as P
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                os.makedirs("docs/data")
                os.environ["GROQ_API_KEY"] = "k"
                with mock.patch("ghintel.ai.router.http_json", FakeHTTP({"api.groq.com": resp({"ok": True})})):
                    out = P.probe({**CFG, "ai": {**CFG["ai"], "order": ["groq", "cerebras"]}})
            finally:
                os.environ.pop("GROQ_API_KEY", None)
                os.chdir(cwd)
        by = {p["name"]: p for p in out["providers"]}
        self.assertEqual(by["groq"]["tests"][0]["status"], 200)
        self.assertEqual(by["cerebras"]["skipped"], "no key configured")


class PrivacyGuardTests(unittest.TestCase):
    def test_redact_drops_parts_that_mention_private_repos_and_scrub_cleans_cache_and_log(self):
        from ghintel.optimizer import privacy as P
        names = {"secret-repo"}
        prop = {"description": "Tool backed by secret-repo storage", "topics": ["docker", "secret-repo"], "summary": "Fine summary.",
                "faq": [{"q": "Where is status kept?", "a": "In the private secret-repo."}, {"q": "How to run?", "a": "docker compose up"}]}
        out, notes = P.redact(prop, names)
        self.assertIsNone(out["description"])
        self.assertEqual(out["topics"], ["docker"])
        self.assertEqual(len(out["faq"]), 1)
        self.assertEqual(out["summary"], "Fine summary.")
        self.assertTrue(notes)
        cache = {"a": {"out": {"a": "uses Secret-Repo"}}, "b": {"out": {"a": "harmless"}}}
        log = [{"readme": {"preview": "see secret-repo"}}, {"readme": {"preview": "ok"}}, {"readme": None}]
        self.assertEqual(P.scrub(cache, log, names), (1, 1))
        self.assertEqual(list(cache), ["b"])
        self.assertEqual(log[1]["readme"]["preview"], "ok")


class PullRequestFollowUp(unittest.TestCase):
    OPEN = {"repo": "o/a", "number": 1, "status": "pending", "opened": "2026-11-10"}

    def test_lazy_mergeable_value_is_polled_until_known_then_merged(self):
        seq = [{"state": "open", "mergeable": None}, {"state": "open", "mergeable": None}, {"state": "open", "mergeable": True}]

        class GW:
            sent = []
            def get(s, path, params=None): return seq.pop(0) if len(seq) > 1 else seq[0], None
            def send(s, m, p, b=None): s.sent.append((m, p)); return 200, {}
        gw, log = GW(), [{"mode": "live", "repo": "a", "readme": dict(self.OPEN)}]
        with mock.patch("time.sleep", lambda s: None):
            E.refresh_prs(gw, log, OCFG, dt.date(2026, 11, 20))
        self.assertEqual(log[0]["readme"]["status"], "merged")
        self.assertEqual(gw.sent, [("PUT", "/repos/o/a/pulls/1/merge")])

    def test_conflicting_pr_is_closed_as_stale_not_declined(self):
        class GW:
            sent = []
            def get(s, path, params=None): return {"state": "open", "mergeable": False}, None
            def send(s, m, p, b=None): s.sent.append((m, p, b)); return 200, {}
        gw, log = GW(), [{"mode": "live", "repo": "a", "readme": dict(self.OPEN)}]
        E.refresh_prs(gw, log, OCFG, dt.date(2026, 11, 20))
        self.assertEqual(log[0]["readme"]["status"], "stale")
        self.assertEqual(gw.sent, [("PATCH", "/repos/o/a/pulls/1", {"state": "closed"})])
        self.assertFalse(S.readme_declined([{"repo": "a", "mode": "live", "date": "2026-11-10", "readme": log[0]["readme"]}], "a", dt.date(2026, 11, 20), 90))
        self.assertFalse(S.has_open_pr(log, "a"))


class InfraAndStubs(unittest.TestCase):
    def test_user_site_and_profile_repo_are_never_selected(self):
        repo = lambda n: {"name": n, "audit": {"score": 10}, "tier": "mid", "v30": 0, "fork": False, "archived": False}
        names = [n for _, n, _, _ in S.select({"optimizer": OCFG}, [repo("octo"), repo("octo.github.io"), repo("tool")], [], dt.date(2026, 11, 20), owner="octo")]
        self.assertEqual(names, ["tool"])

    def test_repeated_stub_replies_bench_a_provider_for_a_week(self):
        stub = lambda body: (200, {}, "OK\r\n")
        h = FakeHTTP({"api.groq.com": stub, "api.cerebras.ai": resp(GOOD)})
        r = Router(CFG, {}, {}, http=h, env={"GROQ_API_KEY": "k", "CEREBRAS_API_KEY": "k"}, sleep=lambda s: None)
        for i in range(3):
            r._st("groq")["cool"] = 0  # pretend the short cooldown elapsed
            r.dead.discard("groq")
            r.chat_json("t", "s", f"u{i}")
        self.assertGreater(r._st("groq")["cool"] - r.now(), 6 * 86400)


class OpenWeightOnly(unittest.TestCase):
    def test_provider_whose_models_are_closed_is_never_called(self):
        chat_calls = []

        def http(method, url, headers, body=None, timeout=45):
            if url.endswith("/models"):
                return 200, {}, [{"name": "openai-fast", "description": "GPT-6 Luna, no reasoning (Azure)", "aliases": ["gpt-oss"]}]
            if "pollinations" in url:
                chat_calls.append(url)
                return resp(GOOD)
            return 503, {}, {"error": "other provider is down"}   # keep the other keyless provider out of the picture
        cfg = {**CFG, "ai": {**CFG["ai"], "order": ["pollinations"], "anon_enabled": True}}
        r = Router(cfg, {}, {}, http=http, env={}, sleep=lambda s: None)
        with self.assertRaises(AllFailed):
            r.chat_json("t", "s", "u")
        self.assertEqual(chat_calls, [], "a closed model must never receive repository text")

    def test_pollinations_with_a_real_open_weight_model_is_used(self):
        def http(method, url, headers, body=None, timeout=45):
            if url.endswith("/models"):
                return 200, {}, [{"name": "openai-fast", "description": "GPT-6 Luna (Azure)"}, {"name": "mistral", "description": "Mistral Small 3.2 24B"}]
            return resp(GOOD)
        cfg = {**CFG, "ai": {**CFG["ai"], "order": ["pollinations"], "anon_enabled": True}}
        r = Router(cfg, {}, {}, http=http, env={}, sleep=lambda s: None)
        _, meta = r.chat_json("t", "s", "u")
        self.assertEqual(meta["model"], "mistral")


class ChurnGuards(unittest.TestCase):
    def test_every_managed_block_is_ignored_when_reading_a_readme(self):
        t = ("# T\n\nReal intro text.\n\n<!-- AUTO-SEO:START -->\nours\n<!-- AUTO-SEO:END -->\n\n## Use\nrun it\n\n"
             "<!-- BRANDING:START -->\n▶️ YouTube: [x](https://youtube.com/x)\n<!-- BRANDING:END -->\n")
        out = G.strip_managed(t)
        self.assertNotIn("ours", out)
        self.assertNotIn("YouTube", out)
        self.assertIn("Real intro text.", out)
        self.assertNotIn("YouTube", G.clean_readme(t, OCFG["block_start"], OCFG["block_end"]))

    def test_another_companys_name_needs_repeated_evidence_as_a_topic(self):
        once = {**CTX, "readme": "# X\n\nAn OpenAI-compatible server for local models. Uses Docker.\n"}
        clean, dropped = G.sanitize({"description": None, "topics": ["openai", "docker"]}, once)
        self.assertEqual(clean["topics"], ["docker"])
        self.assertTrue(any("another company" in d for d in dropped))
        many = {**CTX, "readme": "# X\n\nCalls OpenAI for summaries. Set your OpenAI key. Uses Docker.\n"}
        self.assertEqual(G.sanitize({"topics": ["openai"]}, many)[0]["topics"], ["openai"])

    def test_overwritten_and_generator_managed_readmes_are_detected(self):
        merged = [{"repo": "t", "mode": "live", "date": "2026-11-01", "readme": {"status": "merged"}}]
        self.assertTrue(S.readme_overwritten(merged, "t", "# Regenerated README without our block", OCFG["block_start"]))
        self.assertFalse(S.readme_overwritten(merged, "t", "x " + OCFG["block_start"], OCFG["block_start"]))
        self.assertFalse(S.readme_overwritten([], "t", "# x", OCFG["block_start"]))
        self.assertTrue(G.is_generator_managed("# T\n<!-- keywords: a, b -->", OCFG["generator_markers"]))


class RunGuards(RunIntegration):
    """Re-uses the integration fixture: checks that unchanged READMEs, tiny READMEs and generator READMEs are not touched."""

    def run_opt_cfg(self, dry, **opt):
        from ghintel.optimizer import run as R
        h = FakeHTTP({"api.groq.com": [resp(GOOD), resp({"score": 5, "unsupported": []})] * 3})
        cfg = json.loads(json.dumps(CFG)); cfg["ai"]["order"] = ["groq"]; cfg["optimizer"].update(opt)
        with mock.patch.object(R, "GH", FakeGH), mock.patch("ghintel.ai.router.http_json", h), mock.patch("time.sleep", lambda s: None):
            return R.run(cfg, dry=dry), h

    def test_unchanged_readme_is_skipped_without_model_calls_on_the_next_pass(self):
        self.run_opt_cfg(False)
        os.environ["GHINTEL_TODAY"] = "2026-12-20"   # cooldown over
        counts, h = self.run_opt_cfg(False)
        log = json.load(open("docs/data/optimizer_log.json"))
        self.assertEqual(log[-1]["notes"], ["README unchanged since the last AI pass"])
        self.assertEqual(len(h.calls), 0, "no AI calls for an unchanged README")

    def test_tiny_readme_gets_metadata_but_no_pull_request(self):
        self.run_opt_cfg(False, min_readme_chars=5000)
        log = json.load(open("docs/data/optimizer_log.json"))
        self.assertIsNone(log[0]["readme"])
        self.assertTrue(any("too short" in n for n in log[0]["notes"]))
        self.assertFalse(any(p.endswith("/pulls") for _, p, _ in FakeGH.sent))

    def test_pull_request_cap_per_run(self):
        self.run_opt_cfg(False, max_readme_prs_per_run=0)
        self.assertFalse(any(p.endswith("/pulls") for _, p, _ in FakeGH.sent))
        self.assertTrue(any("limit for this run" in n for n in json.load(open("docs/data/optimizer_log.json"))[0]["notes"]))
