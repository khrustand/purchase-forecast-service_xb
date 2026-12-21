"""Общие разделы и навигация службы заказов."""
from html import escape
from urllib.parse import urlencode


DIRECTIONS = {'/pastry': 'Слойка', '/snacks': 'Снеки', '/confectionery': 'Кондитерка'}
TITLES = {
    'home': 'Главная', 'orders': 'Заказы кулинарии', 'production': 'Кулинария ТТ',
    'trials': 'Тесты и ротация', 'analytics': 'Аналитика кулинарии', 'overview': 'Общая аналитика',
    'position': 'Общая аналитика',
    'closing': 'Общая аналитика',
    'menu': 'Меню', 'reports': 'Отчёты', 'settings': 'Настройки',
    **{path[1:]: title for path, title in DIRECTIONS.items()},
}
CULINARY_VIEWS = {'orders', 'trials', 'analytics'}

NAV_STYLES = """
.app-nav, .section-nav {
  display:flex; flex-wrap:wrap; gap:4px 8px; align-items:center;
  font:500 14px/1.35 Inter,Segoe UI,Arial,sans-serif;
}
.app-nav { margin:0 0 16px; padding:8px; border:1px solid #ded8ce; border-radius:12px; background:white; }
.section-nav { margin:0 0 18px; padding:0 0 12px; border-bottom:1px solid #ded8ce; }
.app-nav a, .section-nav a {
  display:inline-block; padding:9px 11px; border-radius:7px; color:#46544b; text-decoration:none;
}
.app-nav a.active, .section-nav a.active { background:#e4eee6; color:#204733; font-weight:700; }
.app-nav a:hover, .section-nav a:hover { background:#f0f3ef; color:#204733; }
.app-nav a:focus-visible, .section-nav a:focus-visible { outline:2px solid #365f4c; outline-offset:2px; }
@media (max-width:560px) {
  .app-nav { gap:3px; padding:5px; }
  .app-nav a, .section-nav a { padding:8px; font-size:13px; }
}
"""


def render_navigation(view, *, service=None, reserve=None, order_date=None):
    query = {'service': service, 'reserve_cost': reserve} if service is not None else {}

    def url(path, include_date=False):
        params = {'start': order_date, **query} if include_date and order_date else query
        return path + ('?' + urlencode(params) if params else '')

    def tabs(kind, label, entries):
        result = []
        for name, href, current, marked in entries:
            css = ' class="active"' if marked else ''
            state = ' aria-current="page"' if current else (' aria-current="true"' if marked else '')
            result.append(f'<a{css} href="{escape(href, quote=True)}"{state}>{escape(name)}</a>')
        return f'<nav class="{kind}" aria-label="{label}">{"".join(result)}</nav>'

    primary = [
        ('Главная', '/', view == 'home', view == 'home'),
        ('Кулинария', url('/culinary'), view == 'orders', view in CULINARY_VIEWS),
        ('Кулинария ТТ', url('/production', True), view == 'production', view == 'production'),
        *((title, path, view == path[1:], view == path[1:]) for path, title in DIRECTIONS.items()),
        ('Общая аналитика', url('/overview'), view == 'overview', view in {'overview', 'position', 'closing'}),
        ('Меню', '/menu', view == 'menu', view == 'menu'),
        ('Отчёты и настройки', '/reports', view == 'reports', view in {'reports', 'settings'}),
    ]
    secondary = ''
    if view in CULINARY_VIEWS:
        secondary = tabs('section-nav', 'Кулинария', [
            (title, url(path), view == key, view == key)
            for key, title, path in (('orders', 'Заказы', '/culinary'), ('trials', 'Тесты и ротация', '/trials'),
                                     ('analytics', 'Аналитика', '/culinary/analytics'))
        ])
    if view in {'reports', 'settings'}:
        secondary = tabs('section-nav', 'Отчёты и настройки', [
            ('Отчёты', '/reports', view == 'reports', view == 'reports'),
            ('Настройки', '/settings', view == 'settings', view == 'settings'),
        ])
    return f'<style>{NAV_STYLES}</style>' + tabs('app-nav', 'Разделы программы', primary) + secondary
