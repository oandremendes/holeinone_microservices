from backfill_at_code import plan_backfill


def test_plan_maps_and_reports():
    records = [{'id': 1, 'md5': 'aaa'}, {'id': 2, 'md5': 'zzz'},
               {'id': 3, 'md5': None}]
    updates, unmapped = plan_backfill(records, {'aaa': 'JFZ4PTHN-011485'})
    assert updates == [(1, 'JFZ4PTHN-011485')]
    assert unmapped == [2, 3]


def test_plan_empty_map_touches_nothing():
    updates, unmapped = plan_backfill([{'id': 9, 'md5': 'aaa'}], {})
    assert not updates and unmapped == [9]
