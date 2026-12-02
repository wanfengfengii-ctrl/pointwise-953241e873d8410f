import sqlite3
from dataclasses import asdict, dataclass

from source.units import BusinessError


@dataclass(frozen=True)
class CorrectionRequest:
    show_id: str
    request_id: str
    old_release_id: str
    new_release_id: str
    first_changed_unit: str


@dataclass(frozen=True)
class CorrectionOutcome:
    show_id: str
    request_id: str
    old_release_id: str
    new_release_id: str
    status: str
    cut: int | None = None
    first_sequence: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class CorrectionReceipt:
    request: CorrectionRequest
    status: str
    cut: int | None
    first_sequence: int | None
    reason: str | None

    def to_payload(self) -> dict:
        result = {**asdict(self.request), 'status': self.status}
        if self.status == 'succeeded':
            result.update(cut=self.cut, first_sequence=self.first_sequence)
        if self.status == 'rejected':
            result['reason'] = self.reason
        return result


class CorrectionReceiptStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def find(self, show_id: str, request_id: str) -> CorrectionReceipt | None:
        row = self.db.execute(
            'SELECT * FROM correction_receipts WHERE show_id = ? AND request_id = ?',
            (show_id, request_id),
        ).fetchone()
        if row is None:
            return None
        request = CorrectionRequest(
            row['show_id'], row['request_id'], row['old_release_id'], row['new_release_id'],
            row['first_changed_unit'],
        )
        return CorrectionReceipt(request, row['status'], row['cut'], row['first_sequence'], row['reason'])

    def register(self, request: CorrectionRequest) -> CorrectionReceipt:
        previous = self.find(request.show_id, request.request_id)
        if previous is not None:
            if previous.request != request:
                raise BusinessError(409, 'correction_parameters_conflict')
            return previous
        inserted = self.db.execute(
            "INSERT INTO correction_receipts (show_id, request_id, old_release_id, new_release_id, "
            "first_changed_unit, status) VALUES (?, ?, ?, ?, ?, 'pending') ON CONFLICT(show_id) DO NOTHING",
            (request.show_id, request.request_id, request.old_release_id, request.new_release_id,
             request.first_changed_unit),
        )
        if not inserted.rowcount:
            raise BusinessError(409, 'show_correction_already_exists')
        return CorrectionReceipt(request, 'pending', None, None, None)

    def resolve(self, request: CorrectionRequest, outcome: CorrectionOutcome | None) -> CorrectionReceipt:
        receipt = self.find(request.show_id, request.request_id)
        if receipt is None or receipt.request != request:
            raise RuntimeError('待结清勘误原单不存在或原参不符')
        if outcome is None or receipt.status != 'pending':
            return receipt
        if (outcome.show_id, outcome.request_id, outcome.old_release_id, outcome.new_release_id) != (
            request.show_id, request.request_id, request.old_release_id, request.new_release_id,
        ):
            raise RuntimeError('现场勘误结局与发行原单不符')
        if outcome.status == 'pending':
            return receipt
        valid_success = (
            outcome.status == 'succeeded' and outcome.cut is not None and outcome.cut >= 0
            and outcome.first_sequence is not None and outcome.first_sequence > 0 and outcome.reason is None
        )
        valid_rejection = (
            outcome.status == 'rejected' and bool(outcome.reason)
            and outcome.cut is None and outcome.first_sequence is None
        )
        if not (valid_success or valid_rejection):
            raise RuntimeError('现场勘误结局缺少必要证据')
        self.db.execute(
            'UPDATE correction_receipts SET status = ?, cut = ?, first_sequence = ?, reason = ? '
            'WHERE show_id = ? AND request_id = ? AND status = ?',
            (outcome.status, outcome.cut, outcome.first_sequence, outcome.reason,
             request.show_id, request.request_id, 'pending'),
        )
        return CorrectionReceipt(request, outcome.status, outcome.cut, outcome.first_sequence, outcome.reason)
