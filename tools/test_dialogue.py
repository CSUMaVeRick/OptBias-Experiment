"""Local regression tests for task editing, blind validation and direct streaming."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import settings
from decision import INDEPENDENT_QUESTIONS, REVISE, RevisionNeeded, validate_answer
from dialogue import DialogueError, _make_messages
from task_prompt import CONFIG, CONFIG_PATH, PROFILE_PATH, PROMPT, SUPPORT, parse_config, parse_profiles, version_for


class SettingsTests(unittest.TestCase):
    def test_yaml_settings(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(settings, "CONFIG_PATH", Path(tmp) / "config.yaml"):
            path = settings.CONFIG_PATH
            self.assertEqual(settings.admin_password(), "")
            with self.assertRaises(ValueError):
                settings.model_settings()
            path.write_text('admin: {password: "01234"}\nllm: {base_url: "https://test.invalid/v1/", '
                            'model_id: test, api_key: fake}', encoding="utf-8")
            self.assertEqual(settings.admin_password(), "01234")
            self.assertEqual(settings.model_settings(), ("https://test.invalid/v1/chat/completions", "test", "fake"))
            path.write_text("admin: [invalid", encoding="utf-8")
            self.assertEqual(settings.admin_password(), "")
            with self.assertRaises(ValueError):
                settings.model_settings()


class QuestionTests(unittest.TestCase):
    def test_json_contract(self):
        text = CONFIG_PATH.read_text(encoding="utf-8-sig")
        copy = parse_config(json.dumps(CONFIG, sort_keys=True))
        self.assertEqual(version_for(copy), version_for(CONFIG))
        copy["prompt"]["stage_1"] += "测试"
        self.assertNotEqual(version_for(copy), version_for(CONFIG))
        for bad in (text.replace('"stage_1"', '"stage_4"', 1),
                    text.replace('"prompt":', '"prompt": {}, "prompt":', 1),
                    text.replace("{scenario_number}", "{number}", 1),
                    text.replace(json.dumps(PROMPT["stage_1"], ensure_ascii=False), '1', 1),
                    text.replace(INDEPENDENT_QUESTIONS[0], "")):
            with self.assertRaises(ValueError):
                parse_config(bad)
        profiles = PROFILE_PATH.read_text(encoding="utf-8-sig")
        with self.assertRaises(ValueError):
            parse_profiles(profiles.replace("{DEM_AGE}", "{age}", 1))

    def test_personalization_and_control_separation(self):
        demo = dict(DEM_AGE=37, DEM_RESID="城市", DEM_GENDER="男", DEM_EDU="本科", DEM_INCOME=4321)
        for group in ("generic", "personalized_demo", "personalized", "personalized_combined"):
            prompt = _make_messages(group, [], "高", demographics=demo)[0]["content"]
            self.assertIn(PROMPT["guidance"], prompt)
            self.assertEqual("4321" in prompt, group in ("personalized_demo", "personalized_combined"))
            self.assertEqual("信心较高" in prompt, group in ("personalized", "personalized_combined"))
        with self.assertRaises(DialogueError):
            _make_messages("independent", [], None)

    def test_last_step_help_does_not_trigger_summary(self):
        history = []
        for question in INDEPENDENT_QUESTIONS:
            history.extend([{"role": "assistant", "content": question},
                            {"role": "user", "content": "这里是什么意思？"}])
        prompt = _make_messages("generic", history, None, support="clarify")[0]["content"]
        self.assertIn(PROMPT["clarify"], prompt)
        self.assertIn(PROMPT["stage_3"], prompt)
        self.assertNotIn(PROMPT["summary"], prompt)
        summary = _make_messages("generic", history, None)
        self.assertEqual(summary[0]["content"], PROMPT["summary"])
        self.assertEqual(len(summary), 2)
        self.assertNotIn(INDEPENDENT_QUESTIONS[0], summary[1]["content"])


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.question = {"role": "assistant", "content": INDEPENDENT_QUESTIONS[0]}
        self.answer = "我在旅行前一天收到了通知，要求我重新确认住宿订单。"

    @patch("decision._classify")
    def test_local_checks(self, classify):
        prior = [[self.question, {"role": "user", "content": self.answer}]]
        for draft in ("无效作答" * 8, self.answer + "！", INDEPENDENT_QUESTIONS[0]):
            with self.assertRaises(RevisionNeeded):
                validate_answer(draft, [self.question], prior)
        classify.assert_not_called()

    @patch("decision._classify", return_value={"decision": "clarify"})
    def test_short_requests_and_short_answers(self, classify):
        self.assertEqual(validate_answer("什么意思？", [self.question], [])["decision"], "clarify")
        with self.assertRaises(RevisionNeeded):
            validate_answer("我收到包裹通知", [self.question], [])
        with self.assertRaises(RevisionNeeded):
            validate_answer("我不太明白该怎样写出这个情境，可以解释一下吗？", [], [])

    @patch("decision._classify", return_value={"decision": "accept"})
    def test_minimum_excludes_whitespace(self, classify):
        for history in ([], [self.question]):
            with self.assertRaisesRegex(RevisionNeeded, "输入"):
                validate_answer("　\t\n ", history, [])
        with self.assertRaisesRegex(RevisionNeeded, "10"):
            validate_answer("我收到假冒客服短信 \n", [], [])
        classify.assert_not_called()
        self.assertEqual(validate_answer("我收到假冒客服的短信", [], [])["decision"], "accept")
        self.assertEqual(validate_answer("急", [self.question], [])["decision"], "accept")

    @patch("decision._classify", return_value={"decision": "continue"})
    def test_clues_are_grouped_and_blind(self, classify):
        history = [self.question]
        for i, text in enumerate(("急", "马上就要出门了", "怕没地方住")):
            result = validate_answer(text, history, [])
            self.assertEqual(result["decision"], "continue")
            task, material = classify.call_args.args
            self.assertEqual(task, "scenario")
            self.assertEqual(material["当前阶段已有线索"], ["急", "马上就要出门了"][:i])
            self.assertEqual(material["本段已通过的回答"], [])
            history.extend([{"role": "user", "content": text, "validation": result}, self.question])
        with self.assertRaisesRegex(RevisionNeeded, "补充"):
            validate_answer("我一着急就没有心思仔细想。", [], [])

    @patch("decision._classify")
    def test_independent_gate(self, classify):
        prior = [{"role": "user", "content": self.answer}]
        for draft in ("短信", self.answer, INDEPENDENT_QUESTIONS[0]):
            with self.assertRaises(RevisionNeeded):
                validate_answer(draft, [], [prior])
        with self.assertRaises(DialogueError):
            validate_answer(self.answer, prior * 3, [])
        classify.assert_not_called()
        for label in SUPPORT:
            classify.return_value = {"decision": label}
            for turn in range(3):
                with self.assertRaises(RevisionNeeded) as exc:
                    validate_answer("我还是想不出来，请给我举个例子。", prior * turn, [])
                self.assertEqual(str(exc.exception), REVISE)

    @patch("model_api._settings", return_value=("https://unused.invalid", "test", "unused"))
    @patch("model_api.httpx.post")
    def test_missing_or_untrusted_decision_cannot_advance(self, post, settings):
        for reply, finish in [
            ("", "stop"), ('{"decision":"accept"}', "length"),
            ('{"decision":"accept","example":"invented"}', "stop"),
            ('{"decision":"other"}', "stop"), ('{"decision":"revise"}', "stop"),
        ]:
            choice = {"finish_reason": finish, "message": {"content": reply}}
            post.return_value = httpx.Response(200, request=httpx.Request("POST", "https://unused.invalid"),
                                               json={"choices": [choice]})
            with self.assertRaises(DialogueError):
                validate_answer(self.answer, [self.question], [])
        post.side_effect = httpx.ReadTimeout("timeout")
        with self.assertRaises(DialogueError):
            validate_answer(self.answer, [self.question], [])

    @patch("decision._classify", return_value={"decision": "accept"})
    def test_round_specific_and_blind(self, classify):
        for guided in (True, False):
            history, expected = [], []
            for index, task in enumerate(("scenario", "reason", "action")):
                question = self.question if guided else {"role": "assistant", "content": INDEPENDENT_QUESTIONS[index]}
                if guided:
                    history.append(dict(question, metadata={"hidden": "private"}))
                validate_answer(self.answer + task, history, [])
                args = classify.call_args.args
                self.assertEqual(args[0], task)
                self.assertEqual(args[1]["本段已通过的回答"], expected)
                self.assertNotIn("private", json.dumps(args[1]))
                answer = {"role": "user", "content": self.answer + task}
                history.append(dict(answer, validation={"id": "private"}))
                expected.append(answer["content"])


class PromptRunnerTests(unittest.TestCase):
    def setUp(self):
        from tools import test_prompt
        self.runner = test_prompt
        self.data = test_prompt.load_cases(Path(__file__).with_name("prompt_cases.json"))

    def run_sample(self, name, live=True, arm="generic"):
        case = next(c for c in self.data["cases"] if c["id"] == name)
        return self.runner.run_case(case, self.data, arm, 2, live)

    @patch("settings.CONFIG_PATH", Path(__file__).with_name("nonexistent.yaml"))
    @patch("httpx.Client.send", side_effect=AssertionError("unexpected network"))
    def test_preview_never_sends(self, send):
        for arm in self.runner.ARMS:
            for case in self.data["cases"]:
                if arm == "independent" and case["stage"] != "validation":
                    continue
                row = self.run_sample(case["id"], False, arm)
                self.assertEqual(row["status"], "预览", row["checks"])
                self.assertNotIn("Authorization", json.dumps(row))
        send.assert_not_called()

    @patch("httpx.Client.send")
    def test_streamed_text_reaches_participant_unchanged(self, send):
        draft = "当时你正好在等快递，这会怎样影响你对那条短信真假的判断？"

        def respond(client, request, **kwargs):
            chunk = {"choices": [{"delta": {"content": draft}, "finish_reason": "stop"}]}
            return httpx.Response(200, request=request, text="data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n")

        send.side_effect = respond
        with patch("settings.model_settings", return_value=("https://unused.invalid", "test", "test-only-key")):
            row = self.run_sample("reason")
            self.assertEqual(row["status"], "通过", row["checks"])
            send.assert_called_once()
            self.assertEqual(row["calls"][0]["raw"], draft)
            self.assertEqual(row["shown"], draft)
            self.assertNotIn("test-only-key", json.dumps(row))

    @patch("httpx.Client.send", side_effect=httpx.ReadTimeout("timeout"))
    def test_api_error_is_not_a_rejection(self, send):
        with patch("settings.model_settings", return_value=("https://unused.invalid", "test", "test-only-key")):
            for name in ("refusal", "opening"):
                row = self.run_sample(name)
                self.assertEqual(row["status"], "错误")
                self.assertEqual(row["calls"][0]["error"], "ReadTimeout")


if __name__ == "__main__":
    unittest.main()
