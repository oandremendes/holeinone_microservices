import pytest

import api_config


def test_defaults_from_empty_config():
    assert api_config.legacy_apis_enabled(config={}) is False
    a = api_config.get_anthropic(config={'anthropic': {'api_key': 'k'}})
    assert a == {'api_key': 'k', 'model': 'claude-opus-5'}
    o = api_config.get_odoo(config={'odoo': {'webhook_url': 'u', 'api_key': 'k'}})
    assert o['drive_remote'] == 'gdrive:ScanSnap'


def test_legacy_flag_reads_config():
    assert api_config.legacy_apis_enabled(
        config={'legacy_apis': {'enabled': True}}) is True


def test_receiving_is_off_unless_turned_on_with_a_key():
    base = {'odoo': {'webhook_url': 'https://odoo.example', 'api_key': 'OLD', 'drive_remote': 'gdrive:ScanSnap'}}
    assert api_config.get_receiving({})['enabled'] is False
    assert api_config.get_receiving(base)['enabled'] is False
    assert api_config.get_receiving({**base, 'receiving': {'enabled': True}})['enabled'] is False      # no key
    assert api_config.get_receiving({'receiving': {'enabled': True, 'api_key': 'K'}})['enabled'] is False  # no url
    cfg = api_config.get_receiving({**base, 'receiving': {'enabled': True, 'api_key': 'K'}})
    assert cfg == {'enabled': True, 'url': 'https://odoo.example', 'api_key': 'K', 'folder': 'Rececao',
                   'drive_remote': 'gdrive:Rececao', 'scans_remote': 'gdrive:ScanSnap',
                   'timezone': 'Europe/Lisbon', 'link_lookups': 3, 'days': 14,
                   'collect_seconds': 60}


def test_receiving_settings_can_be_changed():
    cfg = api_config.get_receiving({'receiving': {'enabled': True, 'api_key': 'K', 'url': 'https://o2.example/',
                                                  'folder': 'Fotos', 'link_lookups': 0}})
    assert (cfg['url'], cfg['folder'], cfg['drive_remote'], cfg['link_lookups']) == \
           ('https://o2.example/', 'Fotos', 'gdrive:Fotos', 0)


def test_receiving_empty_url_or_key_counts_as_absent():
    base = {'odoo': {'webhook_url': 'https://odoo.example'}}
    cfg = api_config.get_receiving({**base, 'receiving': {'enabled': True, 'url': '', 'api_key': ''}})
    assert (cfg['url'], cfg['api_key'], cfg['enabled']) == ('https://odoo.example', None, False)
    cfg = api_config.get_receiving({'odoo': {'webhook_url': ''},
                                    'receiving': {'enabled': True, 'api_key': 'K'}})
    assert (cfg['url'], cfg['enabled']) == (None, False)


def test_receiving_url_and_key_lose_surrounding_whitespace():
    cfg = api_config.get_receiving({'receiving': {'enabled': True, 'api_key': 'K\n',
                                                  'url': ' https://odoo.example\r\n'}})
    assert (cfg['url'], cfg['api_key'], cfg['enabled']) == ('https://odoo.example', 'K', True)
    base = {'odoo': {'webhook_url': 'https://odoo.example\n'}}
    cfg = api_config.get_receiving({**base, 'receiving': {'enabled': True, 'url': '  ', 'api_key': '   '}})
    assert (cfg['url'], cfg['api_key'], cfg['enabled']) == ('https://odoo.example', None, False)


@pytest.mark.parametrize('key', ['a\nb', 'a\r\nb', 'a\tb', 'a b', 'a\x00b', 'a\x7fb', 'chave\u2019', 'ch\u00e1ve'])
def test_receiving_a_key_that_is_not_visible_ascii_counts_as_absent(key):
    cfg = api_config.get_receiving({'receiving': {'enabled': True, 'api_key': key, 'url': 'https://odoo.example'}})
    assert (cfg['enabled'], cfg['api_key']) == (False, None)


@pytest.mark.parametrize('url', ['https://odoo .example', 'https://odoo\n.example', 'https://od\u00f3o.example'])
def test_receiving_a_url_that_is_not_visible_ascii_counts_as_absent(url):
    cfg = api_config.get_receiving({'receiving': {'enabled': True, 'api_key': 'K', 'url': url}})
    assert (cfg['enabled'], cfg['url']) == (False, None)
