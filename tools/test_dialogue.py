"""Deterministic checks for the answer gate and every visible question prefix."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from decision import RevisionNeeded, validate_answer
from dialogue import ACTIONS, OPENERS, REASONS, SUPPORT, DialogueError, _make_messages, _question_stream


def pieces(text):
    for end in range(1, len(text) + 1):
        yield text[:end]


class QuestionTests(unittest.TestCase):
    def test_invented_details_never_reach_a_partial_bubble(self):
        for model_output, options, source in [
            ("可以想想某一天你在用手机时，收到一条跟银行卡有关的消息。", OPENERS, ""),
            ("比如手机弹出一条短信，说你刚买的东西订单异常。", REASONS, "我在等人联系。"),
            ("你提到“退款”，" + ACTIONS[1], ACTIONS, "我没有听清对方说了什么。"),
            (REASONS[1] + "比如退款短信。", REASONS, "我在等人联系。"),
        ]:
            with self.subTest(model_output=model_output):
                meta = {}
                shown = list(_question_stream(pieces(model_output), options, source, meta))
                self.assertIn(shown[-1], options)
                self.assertTrue(all(shown[-1].startswith(part) for part in shown))
                self.assertTrue(meta["question_fallback"])

    def test_exact_quote_streams(self):
        text = "你提到“没有看清”，" + ACTIONS[2]
        meta = {}
        shown = list(_question_stream(pieces(text), ACTIONS, "我当时没有看清内容", meta))
        self.assertEqual(shown[-1], text)
        self.assertGreater(len(shown), 1)
        self.assertNotIn("question_fallback", meta)

    def test_last_step_help_does_not_trigger_summary(self):
        history = []
        for question in (OPENERS[0], REASONS[0], ACTIONS[0]):
            history.extend([{"role": "assistant", "content": question},
                            {"role": "user", "content": "这里是什么意思？"}])
        prompt = _make_messages("generic", history, None, support="clarify")[0]["content"]
        self.assertIn(SUPPORT["clarify"][2], prompt)
        self.assertNotIn("概括对方的三次回答", prompt)


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.question = {"role": "assistant", "content": OPENERS[0]}
        self.answer = "我在旅行前一天收到了通知，要求我重新确认住宿订单。"

    @patch("decision._classify")
    def test_local_checks(self, classify):
        prior = [[self.question, {"role": "user", "content": self.answer}]]
        for draft in ("无效作答" * 8, self.answer + "！", OPENERS[0]):
            with self.assertRaises(RevisionNeeded):
                validate_answer(draft, [self.question], prior)
        classify.assert_not_called()

    @patch("decision._classify", return_value={"decision": "clarify"})
    def test_short_requests_and_short_answers(self, classify):
        self.assertEqual(validate_answer("什么意思？", [self.question], [])["decision"], "clarify")
        with self.assertRaisesRegex(RevisionNeeded, "10"):
            validate_answer("我收到包裹通知", [self.question], [])
        with self.assertRaises(RevisionNeeded):
            validate_answer("我不太明白该怎样写出这个情境，可以解释一下吗？", [], [])

    @patch("decision._classify", return_value={"decision": "accept"})
    def test_guided_minimum_excludes_whitespace(self, classify):
        for turn in range(3):
            history = [self.question] * (2 * turn + 1)
            with self.assertRaisesRegex(RevisionNeeded, "10"):
                validate_answer("我收到假冒客服短信 \n", history, [])
            result = validate_answer("我收到假冒客服的短信", history, [])
            self.assertEqual(result["decision"], "accept")

    @patch("decision._settings", return_value=("https://unused.invalid", "test", "unused"))
    @patch("decision.httpx.post")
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
        history = []
        for task in ("independent", "scenario", "reason", "action"):
            if task != "independent":
                history.append(dict(self.question, metadata={"hidden": "private"}))
            validate_answer(self.answer + task, history, [])
            args = classify.call_args.args
            self.assertEqual(args[0], task)
            self.assertNotIn("private", json.dumps(args[1]))
            if task != "independent":
                history.append({"role": "user", "content": self.answer + task})


if __name__ == "__main__":
    unittest.main()
