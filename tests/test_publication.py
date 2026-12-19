"""Integration tests for versioned report composition and the source disclosure boundary."""

import json
from io import BytesIO
from unittest import TestCase
from zipfile import ZipFile

from docx import Document
from PIL import Image
from pypdf import PdfReader

from office_tools import figures
from office_tools.datasets import analyze, normalize
from tests import test_reviews, test_schedules


def payload(doc, **changes):
    return {k: doc[k] for k in ('title', 'version', 'blocks', 'status')} | changes


def context(client, quote='窗口实行分时办理。'):
    source = (
        client.post(
            '/api/knowledge/import?filename=记录.txt',
            content=(quote + '\n\n私有材料无关段落。').encode(),
            headers={'Content-Type': 'application/octet-stream'},
        )
        .raise_for_status()
        .json()
    )
    item = client.post('/api/knowledge/search', json={'query': quote}).raise_for_status().json()['items'][0]
    return source['id'], {'id': item['id'], 'quote': quote}


class PublicationTest(test_schedules.Fixture):
    def example(self, name='operations'):
        did = self.client.post('/api/examples/' + name).raise_for_status().json()['id']
        self.path = '/api/reports/' + did
        return self.report(did)

    def test_aggregate_disclosure_explicit_and_reversible(self):
        doc = self.example('office')
        self.assertIn('综合保障部', doc['markdown'])
        design = doc['layout']
        design['views']['attendance']['detail'] = 'none'
        saved = self.client.put(self.path, json=payload(doc, layout=design)).raise_for_status().json()
        self.assertNotIn('综合保障部', json.dumps(saved, ensure_ascii=False))
        inherited = self.client.put(self.path, json=payload(saved, title='新标题')).raise_for_status().json()
        self.assertEqual(inherited['layout'], saved['layout'])
        restored = (
            self.client.put(self.path, json=payload(inherited, layout_from=1)).raise_for_status().json()
        )
        self.assertIn('综合保障部', restored['markdown'])
        self.assertEqual(restored['exhibits'], doc['exhibits'])
        basic = self.client.put(self.path, json=payload(restored, layout=None)).raise_for_status().json()
        self.assertNotIn('layout', basic)
        self.assertNotIn('综合保障部', basic['markdown'])
        self.assertEqual(self.report(doc['id'])['version'], 5)

    def test_month_trend_and_target(self):
        doc = self.example()
        series = doc['exhibits']['services']['series']
        self.assertEqual(series['history']['target'], 350)
        self.assertEqual([n for _, n in series['history']['points']], [295, 358, 342, 320, 400, 280])
        self.assertIn(['现场受理', 1, '240', '130', '-110'], series['category']['rows'])
        self.assertIn('距离目标还差 70次', doc['markdown'])
        self.assertIn('可能解释', doc['markdown'])
        self.assertIn('待确认', doc['markdown'])
        self.assertNotIn('身份同步', doc['markdown'])

    def test_proof_uses_draft_not_persistent_state(self):
        doc = self.example('delivery')
        layout = doc['layout'] | {'summary': '核对样稿未入库', 'toc': True, 'breaks': ['risk', 'gates']}
        res = self.client.post(
            self.path + '/proof?version=1', json=payload(doc, layout=layout)
        ).raise_for_status()
        pdf = PdfReader(BytesIO(res.content))
        self.assertEqual(res.headers['Cache-Control'], 'no-store')
        self.assertEqual(len(pdf.pages), int(res.headers['X-Report-Pages']))
        starts = json.loads(res.headers['X-Report-Starts'])
        self.assertEqual(starts, [pdf.get_destination_page_number(x) + 1 for x in pdf.outline])
        self.assertTrue(starts[0] < starts[1] < starts[2])
        self.assertIn('核对样稿未入库', pdf.pages[0].extract_text())
        self.assertEqual(self.report(doc['id'])['layout'], doc['layout'])
        self.assertEqual(self.client.post(self.path + '/proof?version=2', json=payload(doc)).status_code, 409)

    def test_basic_proof_tracks_pages_and_does_not_save_edits(self):
        doc = self.example()
        basic = self.client.put(self.path, json=payload(doc, layout=None)).raise_for_status().json()
        saved = self.client.post(self.path + '/proof?version=2').raise_for_status()
        self.assertEqual(len(PdfReader(BytesIO(saved.content)).pages), int(saved.headers['X-Report-Pages']))
        edit = payload(basic, title='未保存的简报')
        edit['blocks'][0]['text'] = '核对办理量。' * 600
        proof = self.client.post(self.path + '/proof?version=2', json=edit).raise_for_status()
        pages = PdfReader(BytesIO(proof.content)).pages
        starts = json.loads(proof.headers['X-Report-Starts'])
        self.assertEqual(len(starts), len(edit['blocks']))
        self.assertGreater(starts[1], starts[0])
        for block, num in zip(edit['blocks'], starts, strict=True):
            self.assertIn(block['heading'], pages[num-1].extract_text())
        self.assertIn('未保存的简报', pages[0].extract_text())
        self.assertNotEqual(self.report(doc['id'])['title'], edit['title'])
        self.assertEqual(self.report(doc['id'])['version'], 2)

    def test_personal_text_preview_keeps_its_base_without_overwriting_newer_layout(self):
        first = self.example()
        self.client.put(self.path, json=payload(first, layout=None)).raise_for_status()
        edit = payload(first, title='旧窗口核对')
        preview = self.client.post(self.path + '/preview', json=edit).raise_for_status().json()
        self.assertIn('旧窗口核对', preview['markdown'])
        self.assertIn('按业务类别对照服务量', preview['markdown'])
        self.assertEqual(preview['checks'], first['checks'])
        self.assertTrue(any('摘要' in c['message'] for c in preview['checks']))
        self.assertEqual(self.client.post(self.path + '/proof?version=1', json=edit).status_code, 409)
        self.assertEqual(self.client.put(self.path, json=edit).status_code, 409)
        latest = self.report(first['id'])
        self.assertEqual(latest['version'], 2)
        self.assertNotIn('layout', latest)

    def test_reject_foreign_chart_and_invalid_settings(self):
        doc = self.example()
        for patch in [
            {'views': {'projects': {}}},
            {'views': {'services': {'chart': 'department'}}},
            {'breaks': ['services', 'services']},
            {'breaks': ['bad']},
            {'summary': '非法\x00'},
            {'edition': 'free'},
            {'cover': 1},
            {'views': {'services': {'points': [999]}}},
        ]:
            body = payload(doc, layout=doc['layout'] | patch)
            for method, path in [(self.client.post, '/proof?version=1'), (self.client.put, '')]:
                self.assertEqual(method(self.path + path, json=body).status_code, 422, patch)
        self.assertEqual(self.report(doc['id'])['version'], 1)

    def test_reference_version_survives_removal(self):
        doc = self.example()
        sid, ref = context(self.client)
        view = doc['layout']['views']['services']
        view['context'] = ref | {'quote': '伪造表述'}
        self.assertEqual(self.client.put(self.path, json=payload(doc, layout=doc['layout'])).status_code, 409)
        view['context'] = ref
        saved = self.client.put(self.path, json=payload(doc, layout=doc['layout'])).raise_for_status().json()
        self.client.delete('/api/knowledge/' + sid).raise_for_status()
        again = (
            self.client.put(self.path, json=payload(saved, layout=saved['layout'] | {'cover': False}))
            .raise_for_status()
            .json()
        )
        self.assertIn(ref['quote'], again['markdown'])
        self.assertNotIn('私有材料', again['markdown'])
        self.assertNotIn(ref['id'], again['markdown'])
        self.assertIn('记录.txt', again['markdown'])

    def test_pdf_docx_same_figure_and_real_tables(self):
        doc = self.example('delivery')
        self.assertNotIn('name', doc['exhibits']['projects']['series'])
        options = self.client.get(self.path + '/figures?version=1').json()['projects']
        self.assertIn('name', options)
        self.assertIn(['接口集成', 4, 1, 1, 2, 0], options['category']['rows'])
        self.assertIn('仅列前 8 组', options['name']['note'])
        content = self.client.get(self.path + '/export/docx').raise_for_status().content
        pdf = PdfReader(BytesIO(self.client.get(self.path + '/export/pdf').raise_for_status().content))
        with ZipFile(BytesIO(content)) as z:
            self.assertIsNone(z.testzip())
            img = Image.open(BytesIO(z.read('word/media/image1.png')))
            self.assertEqual(img.size, (1560, 550))
            self.assertEqual(img.tobytes(), pdf.pages[1].images[0].image.convert('RGB').tobytes())
        word = Document(BytesIO(content))
        self.assertIn('已延期 2', word.inline_shapes[0]._inline.docPr.get('descr'))
        self.assertEqual(len(word.tables), 3)
        self.assertEqual(len(word.element.xpath('//w:bookmarkStart')), len(pdf.outline))

    def test_sparse_quarter_retains_month_in_addition_to_trend(self):
        did = self.example()['evidence']['services']['id']
        scope = {
            'title': '二季度办理量',
            'department': '市民服务中心',
            'period': '2026Q2',
            'sources': [did],
            'blocks': [{'key': 'services', 'heading': '窗口办理量'}],
        }
        report = self.client.post('/api/reports', json=scope).raise_for_status().json()
        doc = self.report(report['id'])
        layout = {'edition': 'operations', 'views': {'services': {'chart': 'history'}}}
        preview = self.client.post('/api/reports/' + doc['id'] + '/preview', json=payload(doc, layout=layout))
        text = preview.raise_for_status().json()['markdown']
        self.assertIn('| 2026-04 | 280 |', text)
        self.assertIn('2026Q2', text)

    def test_scheduled_frozen_and_missing(self):
        plan = self.create()
        doc = self.report(self.execute_plan(plan).json()['doc'])
        path = '/api/reports/' + doc['id']
        spec = {'edition': 'operations', 'views': {'services': {'chart': 'history', 'analyze': True}}}
        saved = self.client.put(path, json=payload(doc, layout=spec)).raise_for_status().json()
        self.assertNotIn('乙部', saved['markdown'])
        trend = saved['exhibits']['services']['series']['history']
        self.assertEqual(trend['target'], 100)
        self.assertEqual([n for k, n in trend['points']], [None, None, None, None, 100, 75])
        self.assertIn('缺数', saved['markdown'])
        self.assertNotIn(plan['id'], json.dumps(saved['exhibits']))
        self.upload(
            test_schedules.LEDGER.replace(',75', ',81'), fid=plan['preview']['sources'][0]['id']
        ).raise_for_status()
        self.assertEqual(self.report(doc['id'])['exhibits'], saved['exhibits'])

    def test_per_owner_examples_reuse_inputs(self):
        first = self.example()
        second = self.example()
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(first['evidence'], second['evidence'])
        self.assertEqual(self.client.post('/api/examples/unknown').status_code, 404)


class TeamProofTest(TestCase):
    setUp = test_reviews.TeamTest.setUp
    register = test_reviews.TeamTest.register
    create = test_reviews.TeamTest.create
    send = test_reviews.TeamTest.send
    save = test_reviews.TeamTest.save

    def test_approval_exact_copy_and_reviewer_boundaries(self):
        _, ref = context(self.a)
        layout = {'edition': 'delivery', 'views': {'projects': {'context': ref, 'analyze': True}}}
        saved = self.a.put(self.doc, json=self.save(layout=layout)).raise_for_status().json()
        self.assertEqual(self.b.post(self.doc + '/proof?version=2').status_code, 404)
        self.send(2)
        self.assertEqual(self.b.get(self.doc + '/figures?version=3').status_code, 403)
        self.assertEqual(self.b.post(self.doc + '/proof?version=2').status_code, 404)
        self.assertEqual(self.b.post(self.doc + '/proof?version=3', json=self.save(3)).status_code, 403)
        self.b.post(self.doc + '/proof?version=3').raise_for_status()
        visible = self.b.get(self.doc).json()
        self.assertNotIn(ref['id'], str(visible))
        self.assertNotIn('私有材料', str(visible))
        self.assertIn(ref['quote'], visible['markdown'])
        self.assertEqual(
            self.b.post(
                self.doc + '/decision', json={'version': 3, 'action': 'approve', 'layout': layout}
            ).status_code,
            422,
        )
        self.b.post(self.doc + '/decision', json={'version': 3, 'action': 'approve'}).raise_for_status()
        final = self.a.get(self.doc).json()
        for key in ('exhibits', 'layout', 'markdown'):
            self.assertEqual(saved[key], final[key])
        self.assertEqual(self.c.get(self.doc + '/export/pdf').status_code, 404)

    def test_editor_no_extra_disclosure_or_replacement(self):
        _, private = context(self.b)
        layout = {'edition': 'delivery', 'views': {'projects': {'context': private}}}
        self.assertEqual(self.a.put(self.doc, json=self.save(layout=layout)).status_code, 409)
        _, own = context(self.a)
        layout['views']['projects']['context'] = own
        self.a.put(self.doc, json=self.save(layout=layout)).raise_for_status()
        self.a.put(
            self.doc + '/editors', json={'member': self.cid, 'version': 2, 'allow': True}
        ).raise_for_status()
        self.assertEqual(self.c.get(self.doc + '/figures?version=2').status_code, 403)
        self.assertEqual(self.c.put(self.doc, json=self.save(2, layout=None)).status_code, 403)
        saved = self.c.put(self.doc, json=self.save(2, title='协作保存')).raise_for_status().json()
        self.assertNotIn(own['id'], str(saved))
        self.assertEqual(self.a.get(self.doc).json()['layout']['views']['projects']['context'], own)
        self.assertEqual(self.a.put(self.doc, json=self.save(2, layout=layout)).status_code, 409)

    def test_layout_only_change_visible_on_repeat_review(self):
        self.send(1)
        self.b.post(
            self.doc + '/decision', json={'version': 2, 'action': 'return', 'note': '补充目录'}
        ).raise_for_status()
        self.a.put(self.doc, json=self.save(3, layout={'edition': 'delivery'})).raise_for_status()
        self.send(4)
        self.assertTrue(self.b.get(self.doc).json()['team']['changes']['layout_changed'])


class FigureTest(TestCase):
    def test_category_optional_and_no_invalid_name(self):
        data = {'headers': ['部门', '时间', '办理', '类别'], 'rows': [['甲', '2026-03', '0', '现场']]}
        mapping = {'department': '部门', 'date': '时间', 'count': '办理'}
        self.assertNotIn('category', normalize(data, 'services', mapping)[0])
        self.assertEqual(normalize(data, 'services', mapping | {'category': '类别'})[0]['category'], '现场')
        for invalid in ['', '甲\n乙', '长' * 61]:
            data['rows'][0][-1] = invalid
            with self.assertRaises(ValueError):
                normalize(data, 'services', mapping | {'category': '类别'})

    def test_department_attendance_does_not_compare_incomplete_quarters(self):
        from office_api.workspace import matches

        rows = [
            {'department': dept, 'date': month + '-01', 'expected': 100, 'attended': 90}
            for dept, months in [('甲', ['2025-12', '2026-01', '2026-02', '2026-03']), ('乙', ['2026-01'])]
            for month in months
        ]
        stats = analyze(rows, 'attendance', '甲', '2026Q1') | {'kind': 'attendance'}
        spec = figures.options(rows, stats, '甲', '2026Q1', '2025Q4', matches)['department']
        self.assertEqual(spec['points'], [['甲', 90], ['乙', None]])
        self.assertEqual(spec['rows'], [['甲', 3, '缺数', '90', '缺数'], ['乙', 1, '缺数', '缺数', '缺数']])
        self.assertIn('考勤缺月', spec['note'])

    def test_survey_zero_no_denominator_and_weighted_rates(self):
        rows = [
            {'department': '甲', 'date': '2026-04-01', 'score': score, 'category': group}
            for score, group in [(None, '缺'), (2, '低'), (4, '高'), (5, '高')]
        ]
        stats = analyze(rows, 'surveys', '甲', '2026-04') | {'kind': 'surveys'}
        spec = figures.options(rows, stats, '甲', '2026-04', '2026-03', lambda r, p: r['date'].startswith(p))
        self.assertEqual(dict(spec['category']['points']), {'缺': None, '低': 0, '高': 100})
        self.assertEqual(spec['period']['points'][0][1], 66.67)
        self.assertNotIn('history', spec)
        self.assertIn('不足 30', figures.diagnosis(stats, {})['已知事实'])
