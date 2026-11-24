from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Event
from time import monotonic, sleep
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import article_check, checks, llm
from backend.confirmations import ProblemSnapshot
from backend.evidence import Evidence
from backend.grounding import make_record
from backend.main import create_app


def payload(count=1, text="print(1)", **changes):
    return {"sourceUrl": "https://zhuanlan.zhihu.com/p/123", "title": "安装教程",
            "segments": [{"id": str(index), "text": text} for index in range(count)], **changes}



class CheckTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(llm.os.environ, {
            "ZHIHU_LLM_BASE_URL": "https://model.test", "ZHIHU_LLM_API_KEY": "fixture", "ZHIHU_LLM_MODEL": "fixture",
            "ZHIHU_ACCESS_SECRET": ""}, clear=True))
        self.classify = stack.enter_context(patch.object(
            llm, "complete_json", return_value={"isTutorial": True, "suspects": []}))
        self.search = stack.enter_context(patch.object(article_check, "search_one", return_value=[]))
        self.fetch = stack.enter_context(patch.object(article_check, "fetch_reference", return_value=None))
        self.directory = stack.enter_context(tempfile.TemporaryDirectory())
        self.app = create_app(Path(self.directory) / "checks.sqlite3")
        self.client = stack.enter_context(TestClient(self.app))
        self.manager = self.app.state.check_manager

    def start(self, data, owner=None, *, wait=True):
        headers = {"X-Revisit-Owner": owner} if owner else {}
        response = self.client.post("/api/checks", json=data, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("no-store", response.headers["cache-control"])
        state = response.json()
        deadline = monotonic() + 3
        while wait and state["phase"] not in checks.FINISHED and monotonic() < deadline:
            sleep(0.005)
            state = self.client.get("/api/checks/" + state["id"]).json()
        if wait:
            self.assertIn(state.get("phase"), checks.FINISHED, state)
        return state

    def test_non_tutorial_and_strict_decision(self):
        for decision, phase in ((False, "skipped"), ("false", "failed")):
            with self.subTest(decision=decision):
                self.classify.return_value = {"isTutorial": decision, "suspects": []}
                state = self.start(payload(title=str(decision)))
                self.assertEqual(state["phase"], phase)
        self.search.assert_not_called()
        self.fetch.assert_not_called()

    def test_one_scan_for_925_short_fragments_and_no_search_without_suspects(self):
        data = payload(925, "一行简短的正文")
        body = "\n\n".join(item["text"] for item in data["segments"])
        for legacy in (True, False):
            self.classify.reset_mock()
            if not legacy:
                data.pop("segments")
                data["text"] = body
            state = self.start(data)
            self.assertEqual((state["phase"], state["checked"], state["total"]), ("completed", 1, 1))
            self.assertFalse(state["insufficientEvidence"])
            self.classify.assert_called_once()
            self.assertEqual(self.classify.call_args.args[4]["text"], body)
        self.search.assert_not_called()
        self.fetch.assert_not_called()

    def test_open_sources_review_model_and_utf16_location(self):
        quote = "driver.find_element_by_id('submit')"
        body = "🐍 Selenium 安装教程\n\n" + quote + "\n\nresult_list.append(combined)"
        source = Evidence(url="https://www.selenium.dev/releases/4.3", excerpt="Older locator methods were removed.")
        self.search.return_value = [source]
        verdict = {"candidate": 0, "needsUpdate": True, "sourceId": make_record(source, "search").id,
                   "summary": "旧元素定位方法已移除", "affectedVersions": "Selenium 4.3+",
                   "suggestion": "使用 driver.find_element(By.ID, 'submit')，导入 By。",
                   "authorSuggestion": " 建议在教程示例中补充 By 的导入，更新元素定位这一行，并标注 Selenium 4.3+ 的适用条件。 ",
                   "followAlong": "使用 Selenium 4.3 及以上时，先替换这一行。",
                   "evidenceQuote": "Older locator methods were removed."}
        self.classify.side_effect = [
            {"isTutorial": True, "suspects": [{"quote": quote, "question": "Selenium find_element_by_id removed version"}]},
            {"findings": [verdict], "insufficientEvidence": False},
        ]
        with patch.dict(llm.os.environ, {"ZHIHU_REVIEW_LLM_MODEL": "reviewer", "ZHIHU_ACCESS_SECRET": "fixture"}):
            state = self.start({**payload(0), "text": body})
        self.assertEqual(state["phase"], "completed")
        self.assertEqual(state["groups"], [])
        self.assertEqual(len(state["findings"]), 1)
        finding = state["findings"][0]
        self.assertEqual((finding["quote"], finding["offset"]), (quote, body.index(quote) + 1))
        self.assertEqual(finding["evidenceUrl"], str(source.url))
        self.assertEqual(finding["suggestion"], verdict["suggestion"])
        self.assertEqual(finding["authorSuggestion"], verdict["authorSuggestion"].strip())
        self.assertEqual(finding["followAlong"], verdict["followAlong"])
        self.assertEqual(finding["evidenceQuote"], source.excerpt)
        self.assertEqual([call.args[2] for call in self.classify.call_args_list], ["fixture", "reviewer"])
        self.assertEqual(self.classify.call_args.args[4]["text"], body)
        self.assertTrue(self.search.call_args.kwargs["open_search"])
        self.assertTrue(self.fetch.call_args.kwargs["public"])

    def test_missing_or_invented_source_does_not_create_marker(self):
        self.classify.side_effect = [
            {"isTutorial": True, "suspects": [{"quote": "print(1)", "question": "version boundary"}]},
            {"findings": [{"candidate": 0, "needsUpdate": True, "sourceId": "unavailable", "summary": "变化",
                           "affectedVersions": "2.0", "suggestion": "升级改法"}], "insufficientEvidence": False},
        ]
        state = self.start(payload(automatic=False))
        self.assertEqual(state["phase"], "completed")
        self.assertTrue(state["insufficientEvidence"])
        self.assertEqual(state["findings"], [])

    def test_confirmed_issue_is_rechecked_and_merged_for_the_next_reader(self):
        quote = "display.run_legacy()"
        issue = "display.run_legacy:removed:2.0"
        question = "Display run_legacy removal"
        data = {**payload(0), "text": "Display 教程\n\n" + quote}
        first_owner, second_owner = "a" * 32, "b" * 32
        stage = "record"
        original = Evidence(url="https://display.example/original", excerpt="Legacy method removed in 2.0.")
        current = Evidence(url="https://display.example/current", excerpt="Use run_current() in 2.0.")
        valid = Evidence(url="https://display.example/valid", excerpt="The legacy method works in the selected environment.")
        self.fetch.side_effect = lambda item, *args, **kwargs: make_record(item, "fetched")

        def model(_base, _key, _name, _prompt, parameters, **kwargs):
            if "candidates" not in parameters:
                suspects = {"record": [{"quote": quote, "question": question}],
                            "merge": [{"quote": "run_legacy()", "question": "another phrasing"}]}
                return {"isTutorial": stage != "recover", "suspects": suspects.get(stage, [])}
            candidates = parameters["candidates"]
            prior = [row for row in candidates if "previousIssue" in row]
            if stage != "record":
                self.assertEqual(len(prior), 1)
                self.assertEqual(prior[0]["previousIssue"]["issueCode"], issue)
            if stage in {"valid", "unverified"}:
                row = prior[0]
                source = next(item for item in row["sources"] if item["url"] == str(valid.url))
                return {"findings": [], "insufficientEvidence": stage == "unverified",
                        "stillValid": [{"candidate": row["candidate"], "sourceId": source["id"],
                                        "evidenceQuote": valid.excerpt if stage == "valid" else "made up"}]}
            source = original if stage == "record" else current
            return {"insufficientEvidence": False, "findings": [
                {"candidate": row["candidate"], "needsUpdate": True, "issueCode": issue,
                 "sourceId": next(item["id"] for item in row["sources"] if item["url"] == str(source.url)),
                 "summary": "旧调用已移除" if stage == "record" else "Display 2.0 修改调用",
                 "affectedVersions": "Display 2.0+", "suggestion": "使用新调用" if stage == "record" else "display.run_current()"}
                for row in candidates]}

        self.classify.side_effect = model
        find_count = lambda state: self.client.get(f"/api/checks/{state['id']}/confirmations",
                                                  headers={"X-Revisit-Owner": second_owner}).json()["targets"]
        with patch.dict(llm.os.environ, {"ZHIHU_ACCESS_SECRET": "fixture"}):
            self.search.return_value = [original]
            first = self.start(data, owner=first_owner)
            endpoint = f"/api/checks/{first['id']}/confirmations/finding:0"
            for _ in range(2):
                response = self.client.put(endpoint, json={"confirmed": True}, headers={"X-Revisit-Owner": first_owner})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["count"], 1)
            self.search.return_value = [current]
            for stage in ("merge", "recover"):
                with self.subTest(stage=stage):
                    state = self.start({**data, "title": stage}, owner=second_owner)
                    self.assertEqual(len(state["findings"]), 1)
                    self.assertNotIn("confirmationProblems", state)
                    self.assertEqual(state["findings"][0]["evidenceUrl"], str(current.url))
                    self.assertEqual(state["findings"][0]["suggestion"], "display.run_current()")
                    self.assertEqual(state["unverifiedConfirmations"], 0)
                    self.assertEqual(find_count(state), [{"id": "finding:0", "count": 1, "confirmed": False}])
            self.search.return_value = [valid]
            for stage, count in (("valid", 0), ("unverified", 1)):
                with self.subTest(stage=stage):
                    state = self.start({**data, "title": stage}, owner=second_owner)
                    self.assertEqual(state["findings"], [])
                    self.assertEqual(state["unverifiedConfirmations"], count)
            stage = "edited"
            state = self.start({**data, "text": "Display 教程\n\ndisplay.run_current()"}, owner=second_owner)
            self.assertEqual(state["findings"], [])
            self.assertEqual(state["unverifiedConfirmations"], 0)

    def test_review_rejects_list_append_and_preserves_each_confirmed_code_location(self):
        old = "df = df.append(new_rows)"
        ordinary = "result_list.append(combined)"
        segments = [{"id": "imports", "text": "import pandas as pd"},
                    {"id": "first", "text": "旧示例一\n" + old},
                    {"id": "ordinary", "text": "result_list = []\n" + ordinary},
                    {"id": "last", "text": "旧示例二\n" + old}]
        source = Evidence(url="https://pandas.pydata.org/docs/whatsnew/v2.0.0.html", excerpt="DataFrame.append was removed.")
        self.search.return_value = [source]
        def model(_base, _key, _name, _prompt, data, **kwargs):
            self.assertIn("import pandas as pd", data["text"])
            self.assertIn("result_list = []", data["text"])
            if "candidates" not in data:
                return {"isTutorial": True, "suspects": [
                    {"quote": old, "context": "旧示例一\n" + old, "question": "pandas append removed"},
                    {"quote": ordinary, "question": "Python list append"},
                    {"quote": old, "context": "旧示例二\n" + old, "question": "pandas append removed"},
                ]}
            self.assertEqual([row["quote"] for row in data["candidates"]], [old, ordinary, old])
            return {"findings": [{"candidate": index, "needsUpdate": True, "sourceId": make_record(source, "search").id,
                                  "summary": "DataFrame.append 已移除", "affectedVersions": "pandas 2.0+",
                                  "suggestion": "改用 pd.concat", "followAlong": ["不是字符串"],
                                  "authorSuggestion": ["不是字符串"] if index == 0 else "改用 pd.concat",
                                  "evidenceQuote": "来源里没有这句。"} for index in (0, 2)], "insufficientEvidence": False}
        self.classify.side_effect = model
        with patch.dict(llm.os.environ, {"ZHIHU_ACCESS_SECRET": "fixture"}):
            state = self.start(payload(segments=segments, automatic=False))
        self.assertEqual(state["phase"], "completed")
        for finding in state["findings"]:
            self.assertIsNone(finding["followAlong"])
            self.assertIsNone(finding["authorSuggestion"])
            self.assertIsNone(finding["evidenceQuote"])
        self.assertEqual([item["segmentId"] for item in state["findings"]], ["first", "last"])
        self.assertEqual(state["groups"], [])
        self.assertEqual(self.classify.call_count, 2)
        self.assertEqual(self.search.call_count, 2)

    def test_only_explicit_update_becomes_a_finding(self):
        old = "df.loc[:5].append(df.loc[10]).append(df.loc[15:30:2])"
        valid = "df.loc[pd.Series([False, True, False], index=['viper', 'sidewinder', 'cobra'])]"
        source = Evidence(url="https://pandas.pydata.org/docs/whatsnew/v2.0.0.html", excerpt="DataFrame.append was removed.")
        self.search.return_value = [source]
        source_id = make_record(source, "search").id
        self.classify.side_effect = [
            {"isTutorial": True, "suspects": [
                {"quote": old, "question": "pandas append removed"},
                {"quote": valid, "question": "pandas loc alignable boolean series"},
            ]},
            {"findings": [
                {"candidate": 0, "needsUpdate": True, "sourceId": source_id, "summary": "DataFrame.append 已移除",
                 "affectedVersions": "pandas 2.0+", "suggestion": "改用 pd.concat"},
                {"candidate": 1, "needsUpdate": False, "sourceId": source_id, "summary": "原用法有效，跳过",
                 "affectedVersions": "n/a", "suggestion": "无需改动"},
                {"candidate": 1, "needsUpdate": "true"},
                {"candidate": 1},
            ], "insufficientEvidence": False},
        ]
        with patch.dict(llm.os.environ, {"ZHIHU_ACCESS_SECRET": "fixture"}):
            state = self.start(payload(text=f"{old}\n\n{valid}", automatic=False))
        self.assertEqual(state["phase"], "completed")
        self.assertEqual([finding["quote"] for finding in state["findings"]], [old])
        self.assertFalse(state["insufficientEvidence"])

    def test_repeated_clock_calls_are_reviewed_at_each_original_location(self):
        quote = "start = time.clock()"
        context = f"import time\n{quote}\nwork()"
        suspect = {"quote": quote, "context": context, "question": "Python time.clock removal"}

        def review(_base, _key, _name, _prompt, data, **kwargs):
            if "candidates" not in data:
                return {"isTutorial": True, "suspects": [suspect, suspect]}
            first, second = data["candidates"]
            self.assertTrue(first["before"].endswith("浅拷贝示例\nimport time\n"))
            self.assertTrue(second["before"].endswith(f"{second_section}\nimport time\n"))
            self.assertEqual(first["sources"], second["sources"])
            return {"findings": [
                {"candidate": row["candidate"], "needsUpdate": True, "sourceId": row["sources"][0]["id"],
                 "summary": "time.clock() 已移除", "affectedVersions": "Python 3.8+",
                 "suggestion": "改用 time.perf_counter()"}
                if not row["before"].endswith("Python 3.7 示例\nimport time\n")
                else {"candidate": row["candidate"], "needsUpdate": False}
                for row in (first, second)
            ], "insufficientEvidence": False}

        self.classify.side_effect = review
        for second_section, count in (("深拷贝示例", 2), ("Python 3.7 示例", 1)):
            with self.subTest(second_section=second_section):
                self.fetch.reset_mock()
                body = f"🐍 浅拷贝示例\n{context}\n\n{second_section}\n{context}"
                state = self.start({**payload(0, automatic=False), "text": body})
                self.assertEqual(state["phase"], "completed")
                self.assertFalse(state["insufficientEvidence"])
                self.assertEqual(state["unlocatedCandidates"], 0)
                findings = state["findings"]
                self.assertEqual(len({finding["id"] for finding in findings}), count)
                self.assertEqual([finding["offset"] for finding in findings],
                                 [body.index(quote) + 1, body.rindex(quote) + 1][:count])
                self.assertEqual({finding["segmentId"] for finding in findings}, {"article"})
                self.assertEqual({finding["evidenceUrl"] for finding in findings}, {
                    "https://docs.python.org/3/whatsnew/3.8.html#api-and-feature-removals"})
                self.fetch.assert_called_once()

    def test_clock_migration_groups_four_locations_with_different_review_wording(self):
        start, end = "start = time.clock()", "end = time.clock()"
        body = f"🐍 浅拷贝示例\nimport time\n{start}\ncopy(data)\n{end}\n\n深拷贝示例\n{start}\ndeepcopy(data)\n{end}"

        def review(_base, _key, _name, _prompt, data, **kwargs):
            if "candidates" not in data:
                return {"isTutorial": True, "suspects": [
                    {"quote": start, "question": "Python time.clock removal"}
                ]}
            return {"findings": [
                {"candidate": row["candidate"], "needsUpdate": True, "sourceId": row["sources"][0]["id"],
                 "summary": f"计时写法 {row['candidate']} 需要更新", "affectedVersions": "Python 3.8+",
                 "issueCode": row.get("previousIssue", {}).get("issueCode", ""),
                 "authorSuggestion": "建议作者切换到 time.process_time()。",
                 "suggestion": f"改为 {row['quote'].split(' = ')[0]} = time.perf_counter()"}
                for row in data["candidates"]
            ], "insufficientEvidence": False}

        self.classify.side_effect = review
        state = self.start({**payload(0, automatic=False), "text": body})
        self.assertEqual(state["phase"], "completed")
        self.assertEqual([item["quote"] for item in state["findings"]], [start, end, start, end])
        offsets = [position + 1 for position in (body.index(start), body.index(end), body.rindex(start), body.rindex(end))]
        self.assertEqual([item["offset"] for item in state["findings"]], offsets)
        group, = state["groups"]
        self.assertEqual(group["findingIds"], [item["id"] for item in state["findings"]])
        self.assertEqual(group["summary"], "Python 3.8 移除了 time.clock()")
        self.assertIn("time.perf_counter()", group["suggestion"])
        author_advice, = {item["authorSuggestion"] for item in state["findings"]}
        self.assertIn("起止计时统一更新为 time.perf_counter()", author_advice)

        first_position = body.index(start)
        history = ProblemSnapshot(key="prior-clock", quote=start, before=body[:first_position], after="\ncopy(data)",
                                  question="Python time.clock removal", issueCode="time.clock:removed:3.8",
                                  affectedVersions="Python 3.8+", evidenceUrl=state["findings"][0]["evidenceUrl"],
                                  requiresContext=True)
        with patch.object(checks, "load_confirmed_problems", return_value=[history]):
            refreshed = self.start({**payload(0, automatic=False), "text": body})
        self.assertEqual(refreshed["groups"][0]["confirmationKey"], group["confirmationKey"])
        saved, _ = self.manager.confirmation_snapshot(refreshed["id"])
        self.assertEqual(saved.confirmationProblems[refreshed["findings"][0]["id"]].key, history.key)

        def review_cpu_time(*args, **kwargs):
            response = review(*args, **kwargs)
            for finding in response.get("findings", [])[:2]:
                finding["suggestion"] = finding["suggestion"].replace("perf_counter", "process_time")
            return response

        self.classify.side_effect = review_cpu_time
        state = self.start({**payload(0, automatic=False), "text": body})
        self.assertEqual([len(group["findingIds"]) for group in state["groups"]], [2, 2])
        self.assertIn("time.process_time()", state["groups"][0]["suggestion"])
        self.assertIn("time.perf_counter()", state["groups"][1]["suggestion"])

    def test_missing_quote_is_a_location_issue(self):
        self.classify.return_value = {"isTutorial": True, "suspects": [
            {"quote": "not present", "question": "version boundary"}]}
        state = self.start(payload(automatic=False))
        self.assertEqual((state["phase"], state["unlocatedCandidates"]), ("completed", 1))
        self.assertFalse(state["insufficientEvidence"])
        self.assertEqual(state["findings"], [])
        self.classify.assert_called_once()
        self.search.assert_not_called()
        self.fetch.assert_not_called()

    def test_long_numpy_tutorial_checks_a_missed_dtype_alias_with_version_evidence(self):
        removed = 'values = np.arange(8, dtype=np.int)'
        body = '\n'.join(['import numpy as np', 'a' * 24_000, removed,
                          'fixed = np.arange(8, dtype=np.int32)', '    # dtype=np.int'])

        def respond(_base, _key, _model, _prompt, data, **kwargs):
            if 'candidates' not in data:
                return {'isTutorial': True, 'suspects': []}
            row, = data['candidates']
            self.assertEqual(row['quote'], removed)
            source, = row['sources']
            self.assertIn('1.24.0-notes', source['url'])
            return {'findings': [{'candidate': row['candidate'], 'needsUpdate': True, 'sourceId': source['id'],
                                  'summary': 'np.int 已移除', 'affectedVersions': 'NumPy 1.24+',
                                  'suggestion': 'dtype=int'}], 'insufficientEvidence': False}

        self.classify.side_effect = respond
        state = self.start({**payload(0), 'text': body})
        self.assertEqual([item['quote'] for item in state['findings']], [removed])
        self.assertEqual(state['findings'][0]['offset'], body.index(removed))
        self.assertEqual(article_check.numpy_dtype_suspects(removed, 'import another_package as np'), [])

    def test_selenium_missing_locator_lines_are_independently_reviewed_and_grouped(self):
        calls = ['driver.find_element_by_id("username").send_keys("name")',
                 'driver.find_element_by_id("password").send_keys("example")',
                 'driver.find_element_by_id("login").click()']
        skipped = 'driver.find_element_by_id("control")'
        body = '\n'.join(['from selenium import webdriver', 'driver = webdriver.Chrome()', *calls,
                          skipped, '# driver.find_element_by_id("comment")',
                          'print(\'driver.find_element_by_id("string")\')',
                          'other = webdriver.Chrome()', 'other.find_element_by_id("unrelated")',
                          'driver = other', 'driver.find_element_by_id("rebound")', 'other.quit()'])

        def respond(_base, _key, _model, _prompt, data, **kwargs):
            if 'candidates' not in data:
                return {'isTutorial': True, 'suspects': [
                    {'quote': 'driver.find_element_by_id("username")', 'question': 'Selenium compatibility'}]}
            rows = data['candidates']
            self.assertEqual([row['quote'] for row in rows], [*calls, skipped])
            return {'findings': [{'candidate': row['candidate'], 'needsUpdate': True,
                                  'sourceId': row['sources'][0]['id'], 'summary': '升级定位调用',
                                  'affectedVersions': '4.3.0+', 'suggestion': '改为 find_element(By.ID, id)'}
                                 for row in rows if row['quote'] != skipped], 'insufficientEvidence': False}

        self.classify.side_effect = respond
        state = self.start({**payload(0), 'text': body})
        self.assertEqual([item['quote'] for item in state['findings']], calls)
        group, = state['groups']
        self.assertEqual(group['findingIds'], [item['id'] for item in state['findings']])
        self.assertEqual(group['affectedVersions'], 'Selenium Python 4.3.0 及以上')

    def test_repeated_occurrences_use_bounded_review_batches(self):
        quote = "start = time.clock()"
        review_sizes = []

        def review(_base, _key, _name, _prompt, data, **kwargs):
            if "candidates" not in data:
                return {"isTutorial": True, "suspects": [{"quote": quote, "question": "Python time.clock removal"}]}
            review_sizes.append(len(data["candidates"]))
            return {"findings": [
                {"candidate": row["candidate"], "needsUpdate": True, "sourceId": row["sources"][0]["id"],
                 "summary": "time.clock() 已移除", "affectedVersions": "Python 3.8+",
                 "suggestion": "改用 time.perf_counter()"}
                for row in data["candidates"]
            ], "insufficientEvidence": False}

        self.classify.side_effect = review
        body = ("\n" + quote) * (article_check.MAX_REVIEW_CANDIDATES + 1)
        state = self.start({**payload(0, automatic=False), "text": body})
        self.assertEqual(state["phase"], "completed")
        self.assertTrue(state["incomplete"])
        self.assertFalse(state["insufficientEvidence"])
        self.assertEqual(sum(review_sizes), article_check.MAX_REVIEW_CANDIDATES)
        self.assertTrue(all(size <= article_check.REVIEW_BATCH_SIZE for size in review_sizes))
        self.assertEqual(len(state["findings"]), article_check.MAX_REVIEW_CANDIDATES)
        self.fetch.assert_called_once()

    def test_automatic_reuses_query_variants_but_not_changed_content(self):
        first = self.start(payload())
        second = self.start(payload(sourceUrl="https://zhuanlan.zhihu.com/p/123?utm=2#section"))
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(self.classify.call_count, 1)
        self.assertNotEqual(first["id"], self.start(payload(text="print(2)"))["id"])

    def test_long_article_uses_length_and_continues_after_a_failed_window(self):
        article = "a" * 16010 + "\n\n" + "b" * 16010 + "\n\n" + "c" * 20000
        self.classify.side_effect = [
            {"isTutorial": True, "suspects": []},
            TimeoutError("provider timed out"),
            {"isTutorial": True, "suspects": []},
        ]
        state = self.start({**payload(0), "text": article, "automatic": False})
        self.assertEqual((state["phase"], state["checked"], state["total"]), ("completed", 2, 3))
        self.assertTrue(state["incomplete"])
        self.assertEqual(state["retryableWindows"], 0)
        self.assertIn("部分正文", state["message"])
        self.assertEqual("".join(call.args[4]["text"] for call in self.classify.call_args_list), article)
        self.assertTrue(all(len(call.args[4]["text"]) <= 32000 for call in self.classify.call_args_list))

    def test_automatic_retry_resumes_only_failed_window_and_reuses_latest_result(self):
        quote = "start = time.clock()"
        windows = (f"{'a' * 18000}\n{quote}\n\n", f"{'b' * 18000}\n{quote}\n\n", "c" * 16000)
        scanned = []
        retry_entered, release_retry = Event(), Event()

        def model(_base, _key, _name, _prompt, data, **kwargs):
            text = data["text"]
            if "candidates" not in data:
                scanned.append(text)
                if text == windows[1]:
                    if scanned.count(text) == 1:
                        raise TimeoutError("fixture timeout")
                    retry_entered.set()
                    release_retry.wait(2)
                suspects = [{"quote": quote, "question": "Python time.clock removal"}] if quote in text else []
                return {"isTutorial": True, "suspects": suspects}
            candidate, = data["candidates"]
            return {"findings": [
                {"candidate": candidate["candidate"], "needsUpdate": True, "sourceId": candidate["sources"][0]["id"],
                 "summary": "time.clock() 已移除", "affectedVersions": "Python 3.8+",
                 "suggestion": "改用 time.perf_counter()"}], "insufficientEvidence": False}

        self.classify.side_effect = model
        data = {**payload(0), "text": "".join(windows)}
        owner = "a" * 32
        first = self.start(data, owner)
        self.assertEqual((first["phase"], first["checked"], first["total"]), ("completed", 2, 3))
        self.assertTrue(first["incomplete"])
        self.assertEqual(first["retryableWindows"], 1)
        self.assertEqual(len(first["findings"]), 1)
        self.assertEqual(scanned, list(windows))
        retry = self.start(data, owner, wait=False)
        try:
            self.assertTrue(retry_entered.wait(2))
            self.assertNotEqual(retry["id"], first["id"])
            self.assertEqual(retry["checked"], 2)
            self.assertEqual(self.start(data, owner, wait=False)["id"], retry["id"])
        finally:
            release_retry.set()
        deadline = monotonic() + 3
        while retry["phase"] not in checks.FINISHED and monotonic() < deadline:
            sleep(0.005)
            retry = self.client.get("/api/checks/" + retry["id"]).json()
        self.assertEqual((retry["phase"], retry["checked"], retry["total"]), ("completed", 3, 3))
        self.assertFalse(retry["incomplete"])
        self.assertEqual(retry["retryableWindows"], 0)
        self.assertEqual(retry["findings"][0], first["findings"][0])
        self.assertEqual([item["offset"] for item in retry["findings"]],
                         [windows[0].index(quote), len(windows[0]) + windows[1].index(quote)])
        self.assertEqual(self.client.get("/api/checks/" + first["id"]).json(), first)
        self.assertEqual(self.start(data, owner)["id"], retry["id"])
        self.assertEqual(scanned, [*windows, windows[1]])

    def test_automatic_retry_replaces_partial_window_only_after_review_recovers(self):
        quote = "start = time.clock()"
        first_window = "a" * 18000 + "\n\n"
        second_window = (quote + "\n") * (article_check.REVIEW_BATCH_SIZE + 1) + "b" * 16000
        failed_batch_count = 0

        def model(_base, _key, _name, _prompt, data, **kwargs):
            nonlocal failed_batch_count
            if "candidates" not in data:
                suspects = [{"quote": quote, "question": "Python time.clock removal"}] if quote in data["text"] else []
                return {"isTutorial": True, "suspects": suspects}
            candidates = data["candidates"]
            if len(candidates) == 1 and not failed_batch_count:
                failed_batch_count += 1
                raise TimeoutError("fixture review timeout")
            return {"findings": [
                {"candidate": row["candidate"], "needsUpdate": True, "sourceId": row["sources"][0]["id"],
                 "summary": "time.clock() 已移除", "affectedVersions": "Python 3.8+",
                 "suggestion": "改用 time.perf_counter()"}
                for row in candidates
            ], "insufficientEvidence": False}

        self.classify.side_effect = model
        data = {**payload(0), "text": first_window + second_window}
        partial = self.start(data)
        self.assertEqual(partial["checked"], 1)
        self.assertEqual(partial["retryableWindows"], 1)
        self.assertEqual(len(partial["findings"]), article_check.REVIEW_BATCH_SIZE)
        final = self.start(data)
        self.assertEqual(final["checked"], 2)
        self.assertEqual(final["retryableWindows"], 0)
        self.assertFalse(final["incomplete"])
        offsets = [finding["offset"] for finding in final["findings"]]
        self.assertEqual(offsets, [len(first_window) + i * (len(quote) + 1)
                                   for i in range(article_check.REVIEW_BATCH_SIZE + 1)])
        self.assertEqual([call.args[4]["text"] for call in self.classify.call_args_list
                          if "candidates" not in call.args[4]], [first_window, second_window, second_window])

    def test_coverage_limit_does_not_retry_a_successful_automatic_check(self):
        for data in (payload(omittedCharacters=200), payload(text="distinct step")):
            with self.subTest(data=data):
                if not data.get("omittedCharacters"):
                    self.classify.return_value = {"isTutorial": True, "suspects": [
                        {"quote": "distinct step", "question": "version change"}] * article_check.SCAN_LIMIT}
                    self.classify.side_effect = [self.classify.return_value,
                                                 {"findings": [], "insufficientEvidence": False}]
                first = self.start(data)
                self.assertTrue(first["incomplete"])
                self.assertEqual(first["retryableWindows"], 0)
                calls = self.classify.call_count
                self.assertEqual(self.start(data)["id"], first["id"])
                self.assertEqual(self.classify.call_count, calls)

    def test_owner_scopes_automatic_reuse_and_validates_header(self):
        first = self.start(payload(), "a" * 32)
        self.assertEqual(first["id"], self.start(payload(), "a" * 32)["id"])
        self.assertNotEqual(first["id"], self.start(payload(), "b" * 128)["id"])
        self.assertNotIn("a" * 32, str(first))
        for length in (31, 129):
            response = self.client.post("/api/checks", json=payload(), headers={"X-Revisit-Owner": "a" * length})
            self.assertEqual(response.status_code, 422)

    def test_running_reuse_and_cancel_before_analysis(self):
        entered, release = Event(), Event()
        def classify(*args, **kwargs):
            entered.set()
            release.wait(2)
            return {"isTutorial": True, "suspects": [{"quote": "print(1)", "question": "version change"}]}
        self.classify.side_effect = classify
        with ThreadPoolExecutor(max_workers=2) as executor, patch.object(self.manager, "_executor", executor):
            try:
                first = self.start(payload(), wait=False)
                self.assertTrue(entered.wait(2))
                self.assertEqual(first["id"], self.start(payload(), wait=False)["id"])
                self.assertEqual(self.client.delete("/api/checks/" + first["id"]).json()["phase"], "stopped")
            finally:
                release.set()
        self.search.assert_not_called()

    def test_stop_during_review_discards_late_findings(self):
        entered, release = Event(), Event()
        source = Evidence(url="https://www.selenium.dev/releases/4.3", excerpt="The legacy locator was removed.")
        self.search.return_value = [source]
        def model(_base, _key, _name, _prompt, data, **kwargs):
            if "candidates" not in data:
                return {"isTutorial": True, "suspects": [{"quote": "print(1)", "question": "version"}]}
            entered.set()
            release.wait(2)
            return {"findings": [{"candidate": 0, "needsUpdate": True, "sourceId": make_record(source, "search").id,
                                  "summary": "变化", "affectedVersions": "2+", "suggestion": "改法"}],
                    "insufficientEvidence": False}
        self.classify.side_effect = model
        with patch.dict(llm.os.environ, {"ZHIHU_ACCESS_SECRET": "fixture"}), \
             ThreadPoolExecutor(max_workers=2) as executor, patch.object(self.manager, "_executor", executor):
            try:
                state = self.start(payload(automatic=False), wait=False)
                self.assertTrue(entered.wait(2))
                running = self.client.get("/api/checks/" + state["id"]).json()
                self.assertEqual((running["phase"], running["findings"]), ("checking", []))
                stopped = self.client.delete("/api/checks/" + state["id"]).json()
                self.assertEqual((stopped["phase"], stopped["findings"]), ("stopped", []))
            finally:
                release.set()
        self.assertEqual(self.client.get("/api/checks/" + state["id"]).json(), stopped)

    def test_input_validation(self):
        invalid = [payload(sourceUrl="https://example.com/p/123"), payload(title="x" * 501),
                   payload(0), payload(1001), payload(17, "x" * 6000), payload(text=" "),
                   payload(segments=[{"id": "same", "text": "a"}, {"id": "same", "text": "b"}])]
        for data in invalid:
            with self.subTest(data=str(data)[:80]):
                self.assertEqual(self.client.post("/api/checks", json=data).status_code, 422)
        self.assertEqual(self.client.get("/api/checks/unknown").status_code, 404)

    def test_expiry_capacity_and_failed_retry(self):
        with patch.object(self.manager, "_ttl", -1):
            state = self.start(payload(), wait=False)
            self.assertEqual(self.client.get("/api/checks/" + state["id"]).status_code, 404)
        with patch.object(self.manager, "_capacity", 1):
            first = self.start(payload())
            self.assertNotEqual(first["id"], self.start(payload(text="next"))["id"])
        self.classify.side_effect = ValueError("fixture secret must stay private")
        failed = self.start(payload(text="retry"))
        self.assertEqual(failed["phase"], "failed")
        self.assertNotIn("fixture secret", failed["message"])
        self.assertNotEqual(failed["id"], self.start(payload(text="retry"))["id"])

    def test_running_capacity_stays_bounded_after_stop(self):
        with patch.object(self.manager, "_capacity", 1), patch.object(self.manager._executor, "submit"):
            state = self.start(payload(), wait=False)
            self.client.delete("/api/checks/" + state["id"])
            response = self.client.post("/api/checks", json=payload(text="different"))
            self.assertEqual(response.status_code, 429)


    def test_classifier_reports_same_safe_provider_errors_as_analysis(self):
        for code, message in ((401, "模型鉴权失败"), (429, "请求频率受限")):
            with self.subTest(code=code):
                self.classify.side_effect = HTTPError("https://model.test", code, "fixture secret", None, None)
                state = self.start(payload(title=str(code)))
                self.assertEqual(state["phase"], "failed")
                self.assertIn(message, state["message"])
                self.assertNotIn("fixture secret", state["message"])
        self.search.assert_not_called()


class CheckLifecycleTests(unittest.TestCase):
    def test_app_instances_and_restarted_lifespan_have_independent_jobs(self):
        with tempfile.TemporaryDirectory() as directory:
            first_app = create_app(Path(directory) / "first.sqlite3")
            second_app = create_app(Path(directory) / "second.sqlite3")
            self.assertFalse(hasattr(first_app.state, "check_manager"))
            with TestClient(first_app) as first, TestClient(second_app) as second:
                first_manager = first_app.state.check_manager
                second_manager = second_app.state.check_manager
                self.assertIsNot(first_manager, second_manager)
                with patch.object(first_manager._executor, "submit"), patch.object(second_manager._executor, "submit"):
                    first_state = first.post("/api/checks", json=payload()).json()
                    second_state = second.post("/api/checks", json=payload()).json()
                    self.assertNotEqual(first_state["id"], second_state["id"])
                    self.assertEqual(second.get("/api/checks/" + first_state["id"]).status_code, 404)
                    self.assertEqual(second.delete("/api/checks/" + first_state["id"]).status_code, 404)
                    self.assertEqual(first.get("/api/checks/" + first_state["id"]).status_code, 200)
            for manager in (first_manager, second_manager):
                with self.assertRaises(RuntimeError):
                    manager._executor.submit(lambda: None)
            with TestClient(first_app) as restarted:
                self.assertIsNot(first_app.state.check_manager, first_manager)
                self.assertEqual(restarted.get("/api/checks/" + first_state["id"]).status_code, 404)

    def test_close_stops_running_jobs_cancels_queue_and_releases_executor(self):
        manager = checks.CheckManager(max_workers=1)
        entered, release, closing = Event(), Event(), Event()
        def classify(*args, **kwargs):
            entered.set()
            release.wait(2)
            return checks.Scan(isTutorial=True, suspects=[])
        original_shutdown = manager._executor.shutdown
        def shutdown(**kwargs):
            closing.set()
            return original_shutdown(**kwargs)
        with patch.object(llm, "model_settings", return_value=("base", "key", "model")), \
             patch.object(llm, "model_response", side_effect=classify) as classifier, \
             patch.object(manager._executor, "shutdown", side_effect=shutdown) as close_pool:
            with ThreadPoolExecutor(max_workers=1) as closer:
                try:
                    running = manager.start(checks.CheckRequest(**payload()))
                    self.assertTrue(entered.wait(2))
                    queued = manager.start(checks.CheckRequest(**payload(title="queued")))
                    closed = closer.submit(manager.close)
                    self.assertTrue(closing.wait(2))
                    self.assertEqual(manager.get(running.id).phase, "stopped")
                    self.assertEqual(manager.get(queued.id).phase, "stopped")
                    with self.assertRaises(HTTPException) as error:
                        manager.start(checks.CheckRequest(**payload(title="late")))
                    self.assertEqual(error.exception.status_code, 503)
                finally:
                    release.set()
                closed.result(timeout=2)
            manager.close()
            close_pool.assert_called_once_with(wait=True, cancel_futures=True)
            self.assertEqual(classifier.call_count, 1)
            self.assertFalse(manager._pending)
        with self.assertRaises(RuntimeError):
            manager._executor.submit(lambda: None)


if __name__ == "__main__":
    unittest.main()
