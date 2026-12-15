"""One suite-wide budget, retaining each legacy run's original accounting."""


class SuiteLedger:
    def __init__(self, local, shared, run_id):
        self.local, self.shared, self.run_id = local, shared, run_id

    def __getattr__(self, name):
        return getattr(self.local, name)

    def reserve(self, key, stage, role, payload, amount):
        # Reserve the global cap first. A crash in between conservatively keeps
        # this reservation; it never permits an unreserved request to dispatch.
        parent = self.shared.reserve(self.run_id + "/" + key, stage, role, payload, amount)
        try:
            child = self.local.reserve(key, stage, role, payload, amount)
            self.local.put_once("suite_reservations", str(child), {"parent": parent})
        except Exception:
            self.shared.settle(parent, charge=0, error="not_dispatched_local_reservation_failed")
            raise
        return child

    def settle(self, call_id, response=None, charge=None, error=None):
        link = self.local.get("suite_reservations", str(call_id))
        self.local.settle(call_id, response=response, charge=charge, error=error)
        self.shared.settle(link["parent"], response=response, charge=charge, error=error)

    def recover_pending(self):
        self.local.recover_pending()
