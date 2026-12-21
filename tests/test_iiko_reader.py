import json
from datetime import date
from unittest import TestCase
from unittest.mock import patch

from src.infrastructure.iiko_reader import Reader, session, IikoError


class ReaderTests(TestCase):
    @patch('src.infrastructure.iiko_reader.appdata_env_path')
    @patch('src.infrastructure.iiko_reader._request')
    def test_session_closes_on_failure_and_auth_uses_body(self, request, path):
        path.return_value.read_text.return_value = 'IIKO_BASE_URL=https://example.iiko.it/resto\nIIKO_LOGIN=test\nIIKO_PASSWORD=test'
        request.side_effect = [b'a'*36, IikoError('403'), b'']
        with self.assertRaises(IikoError):
            with session() as reader:
                reader.products(['10'])
        self.assertEqual([call.args[1] for call in request.call_args_list],
                         ['auth', 'v2/entities/products/list?nums=10', 'logout'])
        self.assertIn('pass=', request.call_args_list[0].kwargs['body'])

    @patch('src.infrastructure.iiko_reader._request', return_value=b'{"data":[]}')
    def test_exclude_writeoffs_for_receipts_and_dishes(self, request):
        for receipts in (True, False):
            Reader('example', 'token').sales(date(2026, 12, 31), receipts=receipts)
            query = json.loads(request.call_args.args[3])
            self.assertFalse(query['buildSummary'])
            self.assertEqual(query['filters']['OpenDate.Typed']['to'], '2027-01-01')
            self.assertEqual(query['filters']['NonCashPaymentType.DocumentType'],
                             {'filterType': 'ExcludeValues', 'values': ['WRITEOFF_DOCUMENT']})

    def test_separate_accounts_and_keep_unmatched_lines(self):
        reader = Reader('example', 'token')
        docs = [{'accountId': key, 'documentNumber': key,
                 'items': [{'productId': 'missing', 'cost': 15, 'amount': 1}]} for key in ('meals', 'waste')]
        with patch.object(reader, 'writeoffs', return_value=docs), patch.object(
                reader, '_json', side_effect=[[{'name': 'Списание ретрит', 'id': 'waste'}], {'data': []}]):
            items = reader.retreat_items(date(2026, 12, 13))
        self.assertEqual([(x['document'], x['name']) for x in items], [('waste', None)])
