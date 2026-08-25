import json
import pytest
import sys
from pathlib import Path

# Add parent directory to path so we can import claude_extract
sys.path.insert(0, str(Path(__file__).parent.parent))

import claude_extract as ce


class FakeBlock:
    type = 'text'
    def __init__(self, text): self.text = text


class FakeResponse:
    def __init__(self, text, stop_reason='end_turn', model='claude-opus-5'):
        self.stop_reason = stop_reason
        self.model = model
        self.content = [FakeBlock(text)]


class FakeClient:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []
        self.beta = self
        self.messages = self
    def create(self, **kw):
        self.calls.append(kw)
        return self._responses.pop(0)


GOOD = json.dumps({'supplier_name': 'Novadis', 'supplier_nif': '504350900',
                   'customer_nif': None, 'invoice_ref': 'FT FT100/011485',
                   'date': '2026-03-15', 'due_date': None, 'base_cents': 37458,
                   'iva_cents': 7235, 'total_cents': 44693,
                   'total_vasilhame_cents': None, 'total_document_cents': None,
                   'lines': [{'description': 'Barril', 'supplier_code': None,
                              'quantity': 2, 'unit_price_eur': None,
                              'discount_pct': None, 'iva_rate_pct': 23.0,
                              'line_net_cents': 37458, 'line_total_cents': 44693}],
                   'taxes': []})


@pytest.fixture
def pdf(tmp_path):
    p = tmp_path / 'x.pdf'
    p.write_bytes(b'%PDF-1.4 fake')
    return p


def test_extract_ok(pdf):
    fake = FakeClient([FakeResponse(f'aqui está:\n{GOOD}\nfim')])
    result, raw, served = ce.extract(pdf, supplier='novadis', client=fake)
    assert result.total_cents == 44693
    assert result.lines[0].description == 'Barril'
    assert served == 'claude-opus-5'
    assert 'Notas específicas' in fake.calls[0]['messages'][0]['content'][1]['text']
    assert fake.calls[0]['model'] == 'claude-opus-5'
    # refusal fallback: rescued server-side by Opus 4.8 on a policy decline
    assert fake.calls[0]['betas'] == ['server-side-fallback-2026-07-01']
    assert fake.calls[0]['fallbacks'] == 'default'


def test_extract_reports_fallback_model(pdf):
    fake = FakeClient([FakeResponse(GOOD, model='claude-opus-4-8')])
    result, _, served = ce.extract(pdf, client=fake)
    assert result.total_cents == 44693
    assert served == 'claude-opus-4-8'


def test_extract_retries_bad_json_once(pdf):
    fake = FakeClient([FakeResponse('not json at all'), FakeResponse(GOOD)])
    result, _, _ = ce.extract(pdf, client=fake)
    assert result.total_cents == 44693
    assert len(fake.calls) == 2
    # the re-ask must show the model its own invalid response
    retry_msgs = fake.calls[1]['messages']
    assert [m['role'] for m in retry_msgs] == ['user', 'assistant', 'user']
    assert retry_msgs[1]['content'] == 'not json at all'
    assert 'inválida' in retry_msgs[2]['content']


def test_extract_gives_up_after_two_bad(pdf):
    fake = FakeClient([FakeResponse('junk'), FakeResponse('junk')])
    with pytest.raises(RuntimeError) as e:
        ce.extract(pdf, client=fake)
    assert not isinstance(e.value, ce.PermanentExtractionError)


def test_refusal_is_permanent(pdf):
    fake = FakeClient([FakeResponse('', stop_reason='refusal')])
    with pytest.raises(ce.PermanentExtractionError):
        ce.extract(pdf, client=fake)


def test_meal_suppliers_get_aggregated_lines_prompt(tmp_path):
    import claude_extract as ce
    p = tmp_path / 'x.pdf'
    p.write_bytes(b'%PDF meal')
    meal = ce.build_content(str(p), 'reichurrasco')[1]['text']
    assert 'Despesa Refei' in meal and 'uma linha por taxa' in meal
    plain = ce.build_content(str(p), 'soares')[1]['text']
    assert 'Despesa Refei' not in plain
    # the _nc suffix does not defeat the category
    nc = ce.build_content(str(p), 'reichurrasco_nc')[1]['text']
    assert 'Despesa Refei' in nc


def test_resale_food_supplier_is_never_meal_collapsed(tmp_path):
    """Plate (nome comercial do Sofian): a comida é revendida — a fatura
    tem de ficar totalmente itemizada para o comprado-vs-vendido."""
    import claude_extract as ce
    p = tmp_path / 'x.pdf'
    p.write_bytes(b'%PDF resale')
    assert 'plate' in ce.RESALE_FOOD_SUPPLIERS
    assert not (ce.RESALE_FOOD_SUPPLIERS & ce.MEAL_SUPPLIERS)
    for key in ('plate', 'sofian', 'plate_nc'):
        text = ce.build_content(str(p), key)[1]['text']
        assert 'Despesa Refei' not in text
