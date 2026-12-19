"""Regression cases from the correction and mixed-evidence trials. No live model calls."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from office_flow.author import perform
from office_flow.gateway import Gateway, HandoffError, unpack_reply
from office_flow.probe import _corrected, probe
from office_tools import check, collect, render
from office_tools.report import citation_conflicts, contradictions


class HandoffTests(unittest.TestCase):
    def setUp(self):
        Path(".runtime").mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=".runtime")))
        self.enterContext(patch.dict(os.environ, OFFICE_TEAM_DIR=str(self.root)))
        self.enterContext(
            patch.object(Gateway, "_call", autospec=True, side_effect=self.answer)
        )
        self.messages, self.events, self.proofs, self.packets = [], [], [], []

    def answer(self, gw, sender, key, prompt):
        if "Reply READY only" in prompt:
            return "READY"
        request = json.loads(prompt[prompt.index("{") :])
        target = request["sessionKey"].split(":")[1]
        message = request["message"]
        self.messages.append(message)
        data = json.loads(
            (gw.root / target / message.split()[3]).read_text(encoding="utf8")
        )
        self.proofs.append(data["receipt"])
        self.packets.append(data["data"])
        return json.dumps({"receipt": data["receipt"], "result": next(self.replies)})

    def review(self, *items):
        self.replies = iter(items)
        snapshot = {
            "brief": {},
            "facts": {},
            "joint": [],
            "citations": {"q1": {"text": "草案尚未通过审批。"}},
        }
        sections = [{"key": "records", "heading": "核对", "uses": [], "cites": ["q1"]}]
        completed = {
            "data": {},
            "writer": {"blocks": [dict(sections[0], text="建议核对审批状态。")]},
        }
        return perform(
            "trial",
            "checker",
            "ai",
            snapshot,
            {"sections": sections},
            completed,
            lambda _role, _msg, **details: self.events.append(details),
            saved_steps=3,
        )

    def test_joint_is_not_a_source_and_retry_names_the_real_keys(self):
        def reply(keys):
            return {"priority": keys, "focus": "按月核对", "limits": "无法推断因果"}

        self.replies = iter([reply(['joint', 'surveys', 'q1']), reply(['surveys', 'q1'])])
        snapshot = {'brief': {}, 'facts': {'surveys': {}}, 'joint': [], 'citations': {
            'q1': {'text': '允许核对'}, 'q2': {'text': '不得发送'},
        }}
        section = {'key': 'surveys', 'uses': ['surveys'], 'cites': ['q1']}
        result = perform('trial', 'data', 'ai', snapshot, {'sections': [section]}, {},
                         lambda _role, _msg, **details: self.events.append(details))
        self.assertEqual(result['priority'], ['surveys', 'q1'])
        self.assertEqual([e['category'] for e in self.events if 'category' in e], ['priority'])
        self.assertIn('不能填 joint', self.messages[1])
        self.assertTrue(all(p['allowed_priority'] == ['surveys', 'q1'] for p in self.packets))
        self.assertNotIn('不得发送', str(self.packets))

    def test_strict_envelope_and_challenge(self):
        ok = '{"receipt":"ab","result":"PASS"}'
        self.assertEqual(unpack_reply("```json\n" + ok + "\n```", "ab"), "PASS")
        for text, category in [
            (ok + " REJECT", "envelope"),
            ("答复" + ok, "envelope"),
            ('{"receipt":"ab","result":"REJECT","result":"PASS"}', "envelope"),
            ('{"result":"PASS"}', "missing_receipt"),
            (ok.replace("ab", "aa"), "receipt"),
            ('{"receipt":"ab","result":{}}', "result_type"),
        ]:
            with self.subTest(text=text), self.assertRaises(HandoffError) as failure:
                unpack_reply(text, "ab")
            self.assertEqual(failure.exception.category, category)

    def test_two_free_text_verdicts_cannot_pass(self):
        with self.assertRaises(HandoffError) as failure:
            self.review(
                "事实核对通过：出勤560/502口径正确，建议核对。",
                "不通过。joint段需修改。",
            )
        self.assertEqual(failure.exception.category, "verdict")
        self.assertIn("上次回复无效", self.messages[1])
        self.assertIn("布尔值", self.messages[1])
        self.assertEqual(len(set(self.proofs)), 2)
        self.assertFalse(
            any(
                s in str(self.events + self.messages) for s in [*self.proofs, "560/502"]
            )
        )
        self.assertEqual(
            [x["category"] for x in self.events if "category" in x], ["verdict"] * 2
        )

    def test_wrong_number_in_approval_retry_can_return_rejection(self):
        reject = {"passed": False, "reason": "请区分草案与现行要求。"}
        self.assertEqual(
            self.review({"passed": True, "reason": "出勤560/502口径正确"}, reject),
            reject,
        )
        self.assertIn("不复述数值", self.messages[-1])
        self.assertEqual(self.events[-1]["kind"], "received")

    def test_boolean_reason_and_fields_are_strict_in_both_encodings(self):
        valid = {"passed": True, "reason": "已区分现行制度与未批准草案。"}
        for item in [
            dict(valid, passed="true"),
            dict(valid, passed=1),
            dict(valid, reason=" "),
            dict(valid, reason="字" * 241),
            dict(valid, bypass=True),
            {"reason": "通过"},
        ]:
            with self.subTest(item=item), self.assertRaises(HandoffError):
                self.review(item, json.dumps(item))
        self.assertEqual(self.review(json.dumps(valid)), valid)
        self.assertEqual(self.review(valid), valid)

    def test_probe_checker_must_give_correct_value_when_rejecting(self):
        self.replies = iter(
            ["核对服务满意度", "80%", "服务满意度 90%", "REJECT 90%", "REJECT 90%"]
        )
        with self.assertRaises(HandoffError) as failure:
            probe(progress=lambda *a, **kw: None)
        self.assertEqual(failure.exception.category, "validation")
        expected = {"stats": "80%", "draft": "服务满意度 90%", "satisfied": 8, "valid": 10}
        self.assertEqual(self.packets[3:], [expected, expected])
        self.assertNotIn("80%", self.messages[3])

    def test_probe_does_not_retry_a_real_rejection(self):
        self.replies = iter(
            [
                "核对服务满意度",
                "80%",
                "服务满意度 90%",
                "REJECT 80%",
                "服务满意度 80%",
                "PASS",
                "REJECT 缺少依据",
            ]
        )
        with self.assertRaises(HandoffError) as failure:
            probe(progress=lambda *a, **kw: None)
        self.assertEqual(failure.exception.category, "rejected")
        self.assertEqual(len(self.packets), 7)
        self.assertEqual(
            (self.packets[-1]["satisfied"], self.packets[-1]["valid"]), (8, 10)
        )
        self.assertFalse(_corrected("满意度180%"))
        self.assertFalse(_corrected("满意度80%，或90%"))

    def test_overall_scores_do_not_establish_dimension_ratings(self):
        self.replies = iter([{"passed": True, "reason": "按整体比例通过。"}])
        facts = {"surveys": {"metrics": [{"label": "有效问卷", "value": 40}]}}
        section = {"key": "surveys", "heading": "服务满意度", "uses": ["surveys"]}
        for text in [
            "满意问卷占有效评分的多数，说明行政服务在多数评价维度上获得认可。",
            "各项服务指标均获好评。",
        ]:
            result = perform(
                "trial",
                "checker",
                "ai",
                {"brief": {}, "facts": facts, "joint": []},
                {"sections": [section]},
                {"data": {}, "writer": {"blocks": [dict(section, text=text)]}},
                lambda *args, **kwargs: None,
            )
            self.assertTrue(result["local_check"])
            self.assertFalse(result["passed"])
            self.assertIn("分项", result["reason"])
        self.assertFalse(self.messages)
        quote = "各项服务指标均获好评。"
        self.assertFalse(
            contradictions(quote, {"responses": 40}, excerpts={"q1": quote})
        )
        for text in [
            "多数有效问卷给出了满意评价。",
            "不能推断多数评价维度均获好评。",
            "建议核查各项服务指标。",
        ]:
            self.assertFalse(contradictions(text, {"responses": 40}))
        self.assertFalse(contradictions("各项服务指标均获好评。", {}))

    def test_blank_forms_cannot_be_described_as_valid_scores(self):
        stats = {'responses': 40, 'blank_responses': 2}
        for text in ['有效评分中既有低分记录，也有空白记录，提示评分质量存在差异。',
                     '有效问卷中包含空白评分。', '空白记录仍计入满意度分母。']:
            self.assertTrue(contradictions(text, stats), text)
        for text in ['有效评分中有低分问卷，另有空白记录未纳入分母。', '空白评分未计入有效问卷。',
                     '应避免将空白记录计入满意度分母。', '空白问卷计入记录数，排除在满意度分母外。']:
            self.assertFalse(contradictions(text, stats), text)

    def test_unapproved_draft_is_not_evidence_of_an_active_review(self):
        excerpts = {
            "q1": "现行制度规定低分回访时限为5个工作日。",
            "q2": "时限拟缩短，草案尚未通过审批。",
        }
        for text in [
            "对尚在审批中的调整需说明效力待定。",
            "新时限已正式生效。",
            "草案已获批准。",
        ]:
            self.assertTrue(citation_conflicts(text, excerpts), text)
        for text in [
            "草案尚未通过审批。",
            "需核实是否正在审批中。",
            "不得写成草案已获批准。",
        ]:
            self.assertFalse(citation_conflicts(text, excerpts), text)
        self.assertFalse(
            citation_conflicts(
                "该调整尚在审批中。", {"q2": "方案正在审批中，尚未通过审批。"}
            )
        )

    def test_only_supported_quarterly_observations(self):
        data = collect("tech")
        text = render("tech", data)
        for statement in [
            "人员出勤保持稳定。",
            "在建项目按验收准备推进。",
            "## 可执行建议",
            "本期出勤率上升。",
        ]:
            self.assertTrue(
                check("tech", data, text.replace("\n", "\n" + statement + "\n", 1)),
                statement,
            )
        self.assertFalse(
            check("tech", data, text.replace("\n", "\n数据归档服务仍在推进。\n", 1))
        )
