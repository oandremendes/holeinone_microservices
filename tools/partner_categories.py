"""Vendor -> category seed (spec 2026-08-25, appendix). '?' marks from the
spec were resolved with the owner before running --apply."""
CATEGORIES = {
    # beverage
    'soares': 'beverage', 'teofilo': 'beverage', 'novadis': 'beverage',
    'justdrinks': 'beverage', 'garcias': 'beverage', 'aguia': 'beverage',
    'jmv': 'beverage', 'overseas': 'beverage',
    'absolutlyvintage': 'beverage', 'sumolcompal': 'beverage',
    'winecastle': 'beverage', 'garrafeiranacional': 'beverage',
    'marina': 'beverage',
    # stock (trackable goods)
    'lidl': 'stock', 'spar': 'stock', 'intermarche': 'stock',
    'continente': 'stock', 'pingodoce': 'stock', 'pingo_doce': 'stock',
    'auchan': 'stock', 'orientalshopping': 'stock',
    'seminoshopping': 'stock', 'goldenmarina': 'stock',
    'negociodachina': 'stock', 'yuanhua': 'stock', 'chengzongfei': 'stock',
    'quarteirashopping': 'stock', 'sulcones': 'stock', 'mourapao': 'stock',
    'prosaaromaticas': 'stock', 'delta': 'stock',
    # resale food (Plate is the business name of Sofian)
    'plate': 'resale_food', 'sofian': 'resale_food',
    # makro
    'makro': 'makro', 'makro_gas': 'makro',
}
DEFAULT = 'expense'   # every vendor not listed above
