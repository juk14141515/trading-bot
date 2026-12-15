import copy

from .modules import MODULES


def reconcile(settings):
    result = copy.deepcopy(settings)
    for profiles in result['layouts'].values():
        for profile in profiles.values():
            old_pages = profile['pages']
            pages = {}
            for module in MODULES:
                known = module['panels']
                old = old_pages.get(module['id'], {})
                order = list(dict.fromkeys(identifier for identifier in old.get('order', []) if identifier in known))
                order.extend(identifier for identifier in known if identifier not in order)
                page = {'order': order, 'hidden': list(dict.fromkeys(identifier for identifier in old.get('hidden', []) if identifier in known))}
                if 'geometry' in old:
                    page['geometry'] = {identifier: box for identifier, box in old['geometry'].items() if identifier in known}
                pages[module['id']] = page
            profile['pages'] = pages
    return result
