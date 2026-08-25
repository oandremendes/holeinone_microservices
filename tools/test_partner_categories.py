from partner_categories import CATEGORIES, DEFAULT
from seed_partner_categories import plan_changes


def test_mapping_values_are_valid():
    valid = {'beverage', 'stock', 'resale_food', 'expense', 'makro'}
    assert set(CATEGORIES.values()) <= valid
    assert DEFAULT == 'expense'


def test_plan_updates_existing_match_rows():
    existing = [{'id': 1, 'partner_import': 'lidl', 'invoice_type': 'expense'}]
    updates, creates, unresolved = plan_changes(existing, [],
                                                {'lidl': CATEGORIES['lidl']})
    assert updates == [(1, 'lidl', 'stock')]
    assert not creates and not unresolved


def test_plan_creates_rows_when_partner_resolves():
    partners = [{'id': 7, 'name': 'Plate - Sofian Unip. Lda'}]
    updates, creates, unresolved = plan_changes([], partners,
                                                {'plate': 'resale_food'})
    assert creates == [('plate', 7, 'resale_food')]


def test_plan_reports_unresolved_vendors():
    updates, creates, unresolved = plan_changes([], [], {'plate': 'resale_food'})
    assert unresolved == ['plate']
