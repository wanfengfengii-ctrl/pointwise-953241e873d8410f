from dataclasses import dataclass
from typing import Protocol

from edit.receipts import (
    CorrectionOutcome, CorrectionReceipt, CorrectionReceiptStore,
    CorrectionRequest as CorrectionRequest,
)
from edit.releases import FrozenRelease, ReleaseService
from service.databases import EditorDatabase
from source.units import BusinessError, identifier, required_fields


@dataclass(frozen=True)
class CorrectionOffer:
    show_id: str
    request_id: str
    old_release_id: str
    new_release_id: str
    eligible_cuts: tuple[int, ...]


class CorrectionPlayback(Protocol):
    def loaded_release(self, show_id: str) -> str: ...

    def submit(self, offer: CorrectionOffer, release: FrozenRelease) -> CorrectionOutcome: ...

    def outcome(self, show_id: str, request_id: str) -> CorrectionOutcome | None: ...


class CorrectionService:
    def __init__(self, database: EditorDatabase, playback: CorrectionPlayback):
        self.database = database
        self.playback = playback

    def submit(self, show_id: str, body: dict) -> CorrectionReceipt:
        required_fields(body, 'request_id', 'old_release_id', 'new_release_id', 'first_changed_unit')
        request = CorrectionRequest(
            show_id, identifier(body['request_id'], 'request_id'),
            identifier(body['old_release_id'], 'old_release_id'),
            identifier(body['new_release_id'], 'new_release_id'),
            identifier(body['first_changed_unit'], 'first_changed_unit'),
        )
        loaded = self.playback.loaded_release(show_id)
        with self.database.write() as db:
            receipts = CorrectionReceiptStore(db)
            previous = receipts.find(show_id, request.request_id)
            if previous is not None:
                if previous.request != request:
                    raise BusinessError(409, 'correction_parameters_conflict')
                if previous.status != 'pending':
                    return previous
            if loaded != request.old_release_id:
                raise BusinessError(409, 'wrong_scene_release', release_id=loaded)
            offer, release = self._offer(ReleaseService(db), request)
            receipts.register(request)
        outcome = self.playback.submit(offer, release)
        return self._reconcile(request, outcome)

    def status(self, show_id: str, request_id: str) -> CorrectionReceipt:
        with self.database.read() as db:
            receipt = CorrectionReceiptStore(db).find(show_id, request_id)
        if receipt is None:
            raise BusinessError(404, 'correction_not_found')
        if receipt.status != 'pending':
            return receipt
        return self._reconcile(receipt.request, self.playback.outcome(show_id, request_id))

    def _reconcile(self, request: CorrectionRequest, outcome: CorrectionOutcome | None) -> CorrectionReceipt:
        with self.database.write() as db:
            return CorrectionReceiptStore(db).resolve(request, outcome)

    @staticmethod
    def _offer(releases: ReleaseService, request: CorrectionRequest) -> tuple[CorrectionOffer, FrozenRelease]:
        old = releases.get(request.old_release_id)
        new = releases.get(request.new_release_id)
        if old.release_id == new.release_id or old.script_id != new.script_id or old.units != new.units:
            raise BusinessError(422, 'incompatible_correction_releases')
        if request.first_changed_unit not in old.units:
            raise BusinessError(422, 'unknown_first_changed_unit', unit=request.first_changed_unit)
        latest = old.units.index(request.first_changed_unit)
        common = old.recordings_by_start().keys() & new.recordings_by_start().keys()
        cuts = tuple(sorted(cut for cut in common if cut <= latest))
        return CorrectionOffer(request.show_id, request.request_id, old.release_id, new.release_id, cuts), new
