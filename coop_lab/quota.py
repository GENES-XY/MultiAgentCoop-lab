"""Equal full-trajectory allowances on top of the shared request ledger."""
import threading

from pilot.store import Store, BudgetExceeded


class TrajectoryBudgetExceeded(BudgetExceeded):
    pass


class QuotaStore(Store):
    def __init__(self, path, budget, trajectory_cny):
        super().__init__(path, budget)
        self.trajectory_cny = trajectory_cny
        self.quota_lock = threading.Lock()

    def reserve(self, key, stage, role, payload, amount):
        # Experiment's process-wide run_lock excludes other schedulers; this lock
        # also covers threads sharing this Store. Pending/unknown amounts count.
        with self.quota_lock:
            dispatch = self.records("dispatch")
            logical = dispatch[key]["logical"]
            identity = (logical["case"], logical["arm"])
            keys = {k for k, item in dispatch.items()
                    if (item["logical"]["case"], item["logical"]["arm"]) == identity}
            used = sum(c["charge"] for c in self.calls() if c["request_key"] in keys)
            if used + amount > self.trajectory_cny + 1e-10:
                raise TrajectoryBudgetExceeded("Equal trajectory allowance exhausted; preserve this censored outcome")
            return super().reserve(key, stage, role, payload, amount)
