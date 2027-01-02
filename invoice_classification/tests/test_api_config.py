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
                   'collect_seconds': 60, 'problems': []}


def test_receiving_settings_can_be_changed():
    cfg = api_config.get_receiving({'receiving': {'enabled': True, 'api_key': 'K', 'url': 'https://o2.example/',
                                                  'folder': 'Fotos', 'link_lookups': 0}})
    assert (cfg['url'], cfg['folder'], cfg['drive_remote'], cfg['link_lookups']) == \
           ('https://o2.example/', 'Fotos', 'gdrive:Fotos', 0)


BASE = {'odoo': {'webhook_url': 'https://odoo.example'}}


def receiving(**settings):
    """get_receiving for a block that is turned on and right but for `settings`."""
    return api_config.get_receiving({**BASE, 'receiving': {'enabled': True, 'api_key': 'K', **settings}})


def test_receiving_empty_key_or_webhook_url_counts_as_absent():
    cfg = receiving(api_key='')
    assert (cfg['api_key'], cfg['enabled'], cfg['problems']) == (None, False, ['api_key'])
    cfg = api_config.get_receiving({'odoo': {'webhook_url': ''},
                                    'receiving': {'enabled': True, 'api_key': 'K'}})
    assert (cfg['url'], cfg['enabled'], cfg['problems']) == (None, False, ['url'])


def test_receiving_url_falls_back_only_when_there_is_none():
    for settings in ({}, {'url': None}):
        cfg = receiving(**settings)
        assert (cfg['url'], cfg['enabled'], cfg['problems']) == ('https://odoo.example', True, [])


@pytest.mark.parametrize('url', ['', '  ', 'https://odoo .example', 'https://od\u00f3o.example', 123, False, ['x']])
def test_receiving_a_url_that_is_there_but_unusable_turns_it_off(url):
    cfg = receiving(url=url)
    assert (cfg['url'], cfg['enabled'], cfg['problems']) == (None, False, ['url'])


@pytest.mark.parametrize('key', [123, True, ['K'], {'K': 1}])
def test_receiving_a_key_that_is_not_text_counts_as_absent(key):
    cfg = receiving(api_key=key)
    assert (cfg['api_key'], cfg['enabled'], cfg['problems']) == (None, False, ['api_key'])


def test_receiving_a_webhook_url_that_is_not_text_counts_as_absent():
    cfg = api_config.get_receiving({'odoo': {'webhook_url': 5}, 'receiving': {'enabled': True, 'api_key': 'K'}})
    assert (cfg['url'], cfg['enabled'], cfg['problems']) == (None, False, ['url'])


@pytest.mark.parametrize('folder', ['', ' ', '/', 'a/b', '..', '.', '/etc', 'Rece\u00e7ao', 'a b', 'Rececao\n',
                                    None, 5, ['Rececao']])
def test_receiving_a_folder_that_is_not_a_simple_name_turns_it_off(folder):
    cfg = receiving(folder=folder)
    assert (cfg['enabled'], cfg['folder'], cfg['problems']) == (False, None, ['folder'])


def test_receiving_simple_folder_names():
    for folder in ('Rececao', 'fotos-2027_A', '7'):
        cfg = receiving(folder=folder)
        assert (cfg['enabled'], cfg['folder'], cfg['drive_remote']) == (True, folder, 'gdrive:' + folder)


@pytest.mark.parametrize('name, default', [('days', 14), ('link_lookups', 3), ('collect_seconds', 60)])
def test_receiving_numbers_that_are_wrong_fall_back(name, default):
    for bad in (-1, '5', '', 2.5, 5.0, True, False, None, [5]):
        cfg = receiving(**{name: bad})
        assert type(cfg[name]) is int
        assert (cfg[name], cfg['enabled'], cfg['problems']) == (default, True, [name])
    for good in (0, 7):
        cfg = receiving(**{name: good})
        assert (cfg[name], cfg['problems']) == (good, [])


def test_receiving_names_every_problem():
    assert receiving(api_key=None, folder='a/b', url=' ', days='x')['problems'] == \
           ['url', 'api_key', 'folder', 'days']


@pytest.mark.parametrize('enabled', ['false', 'true', 1, 0, False, None, [True]])
def test_receiving_only_the_boolean_true_turns_it_on(enabled):
    cfg = receiving(enabled=enabled)
    assert (cfg['enabled'], cfg['problems']) == (False, [])
    assert receiving(enabled=enabled, folder='a/b')['problems'] == []     # not turned on: nothing to say


def test_receiving_url_and_key_lose_surrounding_whitespace():
    cfg = api_config.get_receiving({'receiving': {'enabled': True, 'api_key': 'K\n',
                                                  'url': ' https://odoo.example\r\n'}})
    assert (cfg['url'], cfg['api_key'], cfg['enabled']) == ('https://odoo.example', 'K', True)
    base = {'odoo': {'webhook_url': 'https://odoo.example\n'}}
    cfg = api_config.get_receiving({**base, 'receiving': {'enabled': True, 'api_key': '   '}})
    assert (cfg['url'], cfg['api_key'], cfg['enabled']) == ('https://odoo.example', None, False)


@pytest.mark.parametrize('key', ['a\nb', 'a\r\nb', 'a\tb', 'a b', 'a\x00b', 'a\x7fb', 'chave\u2019', 'ch\u00e1ve'])
def test_receiving_a_key_that_is_not_visible_ascii_counts_as_absent(key):
    cfg = api_config.get_receiving({'receiving': {'enabled': True, 'api_key': key, 'url': 'https://odoo.example'}})
    assert (cfg['enabled'], cfg['api_key']) == (False, None)


@pytest.mark.parametrize('url', ['https://odoo .example', 'https://odoo\n.example', 'https://od\u00f3o.example'])
def test_receiving_a_url_that_is_not_visible_ascii_counts_as_absent(url):
    cfg = api_config.get_receiving({'receiving': {'enabled': True, 'api_key': 'K', 'url': url}})
    assert (cfg['enabled'], cfg['url']) == (False, None)
