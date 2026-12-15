"""Schedules are lists of start times, indexed by job-major operation number."""
import random


def instance(seed, n):
    rng = random.Random(seed)
    return [[(m, rng.randint(1, 30)) for m in rng.sample(range(n), n)] for _ in range(n)]


def flat(jobs):
    return [op for job in jobs for op in job]


def verify(jobs, starts):
    ops = flat(jobs)
    n = len(jobs[0])
    if len(starts) != len(ops) or any(type(t) is not int or t < 0 for t in starts):
        raise ValueError("missing or invalid starts")
    machines = {}
    for i, ((m, d), t) in enumerate(zip(ops, starts)):
        if i % n and t < starts[i-1] + ops[i-1][1]:
            raise ValueError("precedence")
        machines.setdefault(m, []).append((t, t+d))
    for intervals in machines.values():
        ordered = sorted(intervals)
        if any(a[1] > b[0] for a, b in zip(ordered, ordered[1:])):
            raise ValueError("machine overlap")
    return max(t+d for t, (_, d) in zip(starts, ops))


def dispatch(jobs, rule, parent=None):
    if rule in ("spt_lib","mwkr_lib"):
        from job_shop_lib import JobShopInstance
        from job_shop_lib.dispatching.rules import DispatchingRuleSolver
        obj = JobShopInstance.from_matrices([[d for _,d in j] for j in jobs],
                                             [[m for m,_ in j] for j in jobs])
        plan = DispatchingRuleSolver(dispatching_rule={"spt_lib":"shortest_processing_time",
            "mwkr_lib":"most_work_remaining"}[rule]).solve(obj)
        starts = [0]*len(flat(jobs))
        for queue in plan.schedule:
            for op in queue:
                starts[op.operation.operation_id] = op.start_time
        return starts
    n = len(jobs[0])
    ptr = [0]*len(jobs)
    jt = [0]*len(jobs)
    mt = [0]*(1+max(m for m, _ in flat(jobs)))
    starts = [0]*(len(jobs)*n)
    for _ in starts:
        def rank(j):
            k = ptr[j]
            m, d = jobs[j][k]
            primary = {"short": d, "work": -sum(x[1] for x in jobs[j][k:]),
                       "ready": max(mt[m], jt[j]), "long": -d}[rule]
            return primary, parent[j*n+k] if parent else j, j
        j = min((j for j in range(len(jobs)) if ptr[j]<n), key=rank)
        k = ptr[j]
        m,d = jobs[j][k]
        starts[j*n+k] = t = max(mt[m],jt[j])
        jt[j] = mt[m] = t+d
        ptr[j] += 1
    return starts


def orders(jobs, s):
    ops = flat(jobs)
    return [sorted((i for i,(mm,_) in enumerate(ops) if mm==m),key=s.__getitem__)
            for m in range(1+max(mm for mm,_ in ops))]


def decode(jobs, queues):
    ops = flat(jobs)
    n = len(jobs[0])
    pred = [{i-1} if i%n else set() for i in range(len(ops))]
    for q in queues:
        for a,b in zip(q,q[1:]):
            pred[b].add(a)
    end, prev = {}, {}
    while len(end)<len(ops):
        todo = [i for i,p in enumerate(pred) if i not in end and p<=end.keys()]
        if not todo:
            return None, []
        for i in todo:
            prev[i] = max(sorted(pred[i]), key=end.get, default=None)
            end[i] = end.get(prev[i],0)+ops[i][1]
    i = max(end,key=end.get)
    path = []
    while i is not None:
        path.append(i)
        i = prev[i]
    return [end[i]-ops[i][1] for i in range(len(ops))], list(reversed(path))


def moves(jobs, s):
    ops = flat(jobs)
    _, path = decode(jobs,orders(jobs,s))
    return [(a,b) for a,b in zip(path,path[1:]) if ops[a][0]==ops[b][0]]


def repair(jobs, s, machine):
    from ortools.sat.python import cp_model
    model = cp_model.CpModel()
    ops = flat(jobs)
    horizon = verify(jobs,s)
    x = [model.new_int_var(0,horizon-d,f"s{i}") for i,(_,d) in enumerate(ops)]
    iv = [model.new_fixed_size_interval_var(x[i],d,f"o{i}") for i,(_,d) in enumerate(ops)]
    for i in range(len(x)):
        if i%len(jobs[0]):
            model.add(x[i]>=x[i-1]+ops[i-1][1])
        model.add_hint(x[i],s[i])
    for m,q in enumerate(orders(jobs,s)):
        model.add_no_overlap([iv[i] for i in q])
        if m!=machine:
            for a,b in zip(q,q[1:]):
                model.add(x[b]>=x[a]+ops[a][1])
    last = model.new_int_var(0,horizon,"makespan")
    model.add_max_equality(last,[v+d for v,(_,d) in zip(x,ops)])
    model.minimize(last)
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 0
    solver.parameters.max_deterministic_time = .03
    status = solver.solve(model)
    if status not in (cp_model.FEASIBLE,cp_model.OPTIMAL):
        return list(s), "timeout" if status==cp_model.UNKNOWN else "solver_failure"
    return [solver.value(v) for v in x],"ok"


def swap(jobs,s,opt):
    if opt=="retain":
        return list(s),"ok"
    a,b = map(int,opt.split(":"))
    qs = orders(jobs,s)
    q = qs[flat(jobs)[a][0]]
    k = q.index(a)
    q[k:k+2] = [b,a]
    candidate,_ = decode(jobs,qs)
    return (candidate,"ok") if candidate else (list(s),"infeasible")


# Plugin contract: menu(jobs, incumbent) -> strings; execute -> starts,status.
ROUTES = {
    "A": (lambda j,s:["short","work","ready","long","spt_lib","mwkr_lib"],lambda j,s,a:(dispatch(j,a,s),"ok")),
    "B": (lambda j,s:[f"{a}:{b}" for a,b in moves(j,s)] or ["retain"],swap),
    "C": (lambda j,s:[str(i) for i in range(len(orders(j,s)))],
          lambda j,s,a:repair(j,s,int(a))),
}
