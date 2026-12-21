"""Ручные заказы морсов по датам поставки."""

from dataclasses import dataclass
import json
from pathlib import Path


@dataclass(frozen=True)
class MorsOrderLine:
    sku: str
    name: str
    packs: int
    pack_size: int
    shelf_life_days: int

    def __post_init__(self) -> None:
        if not isinstance(self.sku, str) or not self.sku.strip() or not isinstance(self.name, str) or not self.name.strip():
            raise ValueError('Укажите артикул и название морса.')
        if any(type(value) is not int or value <= 0 for value in (self.packs, self.pack_size, self.shelf_life_days)):
            raise ValueError('Укажите целые положительные значения для упаковок, фасовки и срока годности.')

    @property
    def bottles(self) -> int:
        return self.packs * self.pack_size


def load_mors_order(path: Path, delivery_day: str) -> tuple[MorsOrderLine, ...]:
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return ()
    if not isinstance(data, dict):
        raise ValueError('Заказы морсов должны быть сгруппированы по датам.')
    rows = data.get(delivery_day, [])
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError('Для даты поставки нужен список позиций морса.')
    lines = tuple(MorsOrderLine(**row) for row in rows)
    if len({line.sku for line in lines}) != len(lines):
        raise ValueError('В заказе морсов повторяется артикул.')
    return lines
