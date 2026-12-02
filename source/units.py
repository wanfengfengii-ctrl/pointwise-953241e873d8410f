from dataclasses import dataclass


class BusinessError(Exception):
    def __init__(self, status: int, code: str, **details):
        super().__init__(code)
        self.status = status
        self.payload = {'error': code, **details}


def identifier(value, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or value in {'.', '..'}
        or '/' in value
        or any(ord(character) < 32 or 0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise BusinessError(400, 'invalid_identifier', field=field)
    return value


def identifier_list(value, field: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise BusinessError(400, 'expected_list', field=field)
    return tuple(identifier(item, field) for item in value)


def required_fields(data: dict, *names: str) -> None:
    missing = sorted(set(names) - data.keys())
    extra = sorted(data.keys() - set(names))
    if missing or extra:
        raise BusinessError(400, 'invalid_fields', missing=missing, extra=extra)


@dataclass(frozen=True)
class NarrationUnit:
    unit_id: str


@dataclass(frozen=True)
class UnitOrder:
    units: tuple[NarrationUnit, ...]

    @classmethod
    def from_ids(cls, unit_ids) -> 'UnitOrder':
        ids = identifier_list(unit_ids, 'units')
        if not ids or len(set(ids)) != len(ids):
            raise BusinessError(422, 'invalid_script_order')
        return cls(tuple(NarrationUnit(unit) for unit in ids))

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(unit.unit_id for unit in self.units)

    def recording_span(self, coverage: tuple[str, ...]) -> tuple[int, int]:
        if not coverage:
            raise BusinessError(422, 'empty_recording_coverage')
        order = self.ids
        known = set(order)
        unknown = [unit for unit in coverage if unit not in known]
        if unknown:
            raise BusinessError(422, 'unknown_narration_unit', units=unknown)
        start = order.index(coverage[0])
        end = start + len(coverage)
        if order[start:end] != coverage:
            raise BusinessError(422, 'noncontiguous_recording_coverage', units=coverage)
        return start, end
