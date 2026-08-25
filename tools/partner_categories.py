"""Vendor -> category seed (spec 2026-08-25, appendix). '?' marks from the
spec were resolved with the owner before running --apply."""
CATEGORIES = {
    # beverage
    'soares': 'beverage', 'teofilo': 'beverage', 'novadis': 'beverage',
    'justdrinks': 'beverage', 'garcias': 'beverage',
    'jmv': 'beverage', 'overseas': 'beverage',
    'absolutlyvintage': 'beverage', 'sumolcompal': 'beverage',
    'winecastle': 'beverage', 'garrafeiranacional': 'beverage',
    # stock (trackable goods)
    'lidl': 'stock', 'spar': 'stock', 'intermarche': 'stock',
    'continente': 'stock', 'pingodoce': 'stock', 'pingo_doce': 'stock',
    # auchan is mixed (fruit/drinks AND equipment): default stock like the
    # other supermarkets; odd baskets get the per-invoice override
    'auchan': 'stock', 'orientalshopping': 'stock',
    'seminoshopping': 'stock', 'goldenmarina': 'stock',
    'negociodachina': 'stock', 'yuanhua': 'stock', 'chengzongfei': 'stock',
    'quarteirashopping': 'stock', 'sulcones': 'stock',
    'prosaaromaticas': 'stock', 'delta': 'stock',
    # resale food (key 'plate'; the legal supplier is named Sofian)
    'plate': 'resale_food',
    # landlords/collision guards (fixed 2026-08-25 after false name-matches)
    'aguia': 'expense', 'estrelaguia': 'expense', 'constamarina': 'expense',
    'mourapao': 'expense',  # restaurant/café (staff meals), not a supplier
    'marina': 'expense',    # Marina de Vilamoura: esplanade/deck concession rents
    # makro
    'makro': 'makro', 'makro_gas': 'makro',
}
DEFAULT = 'expense'   # every vendor not listed above
