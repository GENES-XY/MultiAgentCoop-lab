import json
from pathlib import Path
import sqlite3
import io
import zipfile
import hashlib

import pytest

from coop_lab.workbench import scenarios
from coop_lab.workbench.state import State
from coop_lab.workbench.worker import run_worker
from coop_search import shop


def test_shop_same_frozen_tasks_all_rules_and_determinism():
    spec=scenarios.preview({"scenario":"shop","cases":2,"size":4,"seed":7})
    assert len(spec["trials"])==8
    for case in ("shop-dev-7","shop-dev-8"):
        tasks=[t["case"] for t in spec["trials"] if t["case"]["id"]==case]
        assert all(t==tasks[0] for t in tasks)
    for trial in spec["trials"]:
        a,b=scenarios.schedule_trial(trial),scenarios.schedule_trial(trial)
        assert a["schedule"]==b["schedule"]
        assert shop.verify(trial["case"]["jobs"],[op["start"] for op in a["schedule"]])==a["makespan"]


@pytest.mark.parametrize("body",[
    {"scenario":"formal"}, {"scenario":"shop","cases":0}, {"scenario":"shop","cases":True},
    {"scenario":"shop","size":100}, {"scenario":"shop","rules":["short","short"]},
    {"scenario":"shop","rules":["short","arbitrary"]}, {"scenario":"shop","live":True},
    {"scenario":"rts","map":"new-heldout-map"}, {"scenario":"rts","rotations":[True]},
    {"scenario":"rts","minutes":1}, {"scenario":"rts","minutes":31},
])
def test_invalid_native_configs_rejected(body):
    with pytest.raises(ValueError):scenarios.preview(body)


def test_shop_worker_resume_preserves_completed_trials(tmp_path,monkeypatch):
    state=State(tmp_path)
    job=scenarios.freeze(state,{"scenario":"shop","cases":2,"idempotency_key":"recovery"})
    assert scenarios.freeze(state,{"scenario":"shop","cases":2,"idempotency_key":"recovery"})["id"]==job["id"]
    state.control(job["id"],"start")
    original=scenarios.schedule_trial
    called=[]
    def interrupted(trial):
        called.append(trial["id"])
        if len(called)==2:raise RuntimeError("injected engine failure")
        return original(trial)
    monkeypatch.setattr(scenarios,"schedule_trial",interrupted)
    run_worker(tmp_path,once=True)
    assert state.job(job["id"])["execution_status"]=="failed"
    first=called[0]
    def resumed(trial):
        assert trial["id"]!=first
        return original(trial)
    monkeypatch.setattr(scenarios,"schedule_trial",resumed)
    state.control(job["id"],"resume");run_worker(tmp_path,once=True)
    result=state.job(job["id"])
    assert result["execution_status"]=="succeeded",result["error"]
    p=state.directory/"jobs"/job["id"]/"report.json"
    report=json.loads(p.read_text(encoding="utf-8"))
    assert len(report["rows"])==8 and report["api_cny"]==0
    with zipfile.ZipFile(io.BytesIO(scenarios.export(state,job["id"]))) as z:
        checks=json.loads(z.read("checksums.json"))
        assert all(hashlib.sha256(z.read(k)).hexdigest()==v for k,v in checks.items())
    assert any(e["kind"]=="native_trial_failed" for e in state.events(job["id"]))
    with sqlite3.connect(tmp_path/"runs"/job["spec"]["units"][0]["id"]/"run.sqlite") as db:
        assert db.execute("SELECT COUNT(*) FROM calls").fetchone()[0]==0


def test_engine_wrong_hash_rejected(tmp_path):
    for name in ("warzone2100.exe","mp.wz","base.wz"):(tmp_path/name).write_bytes(b"wrong")
    with pytest.raises(ValueError,match="pinned"):
        scenarios.engine_check(tmp_path/"warzone2100.exe",tmp_path/"mp.wz")


def test_rts_frozen_routes_positions_opponents_and_timeout_label(monkeypatch):
    monkeypatch.setattr(scenarios,"engine_check",lambda *a:{"paths":{},"hashes":{}})
    spec=scenarios.preview({"scenario":"rts","rotations":[0,1,2,3],"bases":["small","advanced"]})
    assert len(spec["trials"])==24
    assert all(t["case"]["routes"][1:]==["hover","turtle"] for t in spec["trials"])
    rows=[{**spec["trials"][i],"result":{"winner":None,"timeout":True,"seed":123}} for i in range(3)]
    result=scenarios.report(spec,rows)
    assert result["duplicate_seeds"]==[123]
    assert result["quality"]=="needs_review"
    assert all(g["timeouts"]==1 and g["sole_wins"]==0 for g in result["groups"])


def test_native_manifest_mutation_and_artifact_access(tmp_path):
    state=State(tmp_path)
    j=scenarios.freeze(state,{"scenario":"shop"})
    with pytest.raises(ValueError,match="Unknown"):
        scenarios.artifact(state,j["id"],"../x","replay")
    with pytest.raises(ValueError,match="Only"):
        scenarios.artifact(state,j["id"],"x","secret")
    with state.db() as db:
        db.execute("UPDATE jobs SET spec='{}' WHERE id=?",(j["id"],))
    with pytest.raises(ValueError,match="hash"):
        state.job(j["id"])


def test_replay_header_seed(tmp_path):
    p=tmp_path/"demo.wzrp";data=json.dumps({"gameOptions":{"randSeed":37}}).encode()
    p.write_bytes(b"WZrp"+len(data).to_bytes(4,"big")+data)
    assert scenarios.replay_seed(p)==37
    p.write_bytes(b"bad")
    with pytest.raises(ValueError):scenarios.replay_seed(p)


def test_workbench_navigation_ids_are_unique():
    from html.parser import HTMLParser
    class Elements(HTMLParser):
        def __init__(self):
            super().__init__(); self.ids=[]; self.links=[]; self.pages=set()
        def handle_starttag(self, tag, attrs):
            a=dict(attrs)
            if "id" in a: self.ids.append(a["id"])
            if tag=="a" and a.get("href", "").startswith("#"): self.links.append(a["href"][1:])
            if "page" in a.get("class", "").split(): self.pages.add(a.get("id"))
    parser=Elements()
    parser.feed((Path(scenarios.__file__).parent/"static/index.html").read_text(encoding="utf-8"))
    assert len(parser.ids)==len(set(parser.ids))
    assert set(parser.links)<=parser.pages
    assert "native-scenes" in parser.pages

def test_exchange_matches_model_inputs_and_keeps_failed_delivery(tmp_path):
    from coop_lab import plugins, protocol
    from coop_lab.workbench import shop_exchange
    from pilot.config import canonical

    strategy = plugins.register(tmp_path / "strategies", {
        "name": "selector", "kind": "python",
        "source": 'def organize(packet):\n    return {"instruction": "", "evidence_ids": [packet["evidence"][0]["id"]]}',
    })
    inputs = []

    def transport(payload, context):
        inputs.append(payload["messages"])
        response = shop_exchange.fixture(payload, context)
        if len(inputs) in (1, 3):
            response["choices"][0]["message"]["content"] = canonical({"text": "x" * 257})
        return response

    args = (tmp_path / "run", strategy, 76100, 1, 5)
    config = protocol.default_config()
    result = shop_exchange.run_frozen(*args, model_config=config, transport=transport)
    assert inputs[0][1] == inputs[2][1]
    assert inputs[1] == inputs[3]
    assert len(result["calls"]) == 4 and result["api_cny"] == 0
    for arm in ("model_free", "model_plugin"):
        decision = result["rows"][0]["arms"][arm]
        assert decision["delivery_valid"] is False and decision["bytes"] == 0
        assert decision["raw_summary"] == "x" * 257
    assert shop_exchange.run_frozen(*args, model_config=config, transport=transport) == result
    assert len(inputs) == 4

def test_exchange_silent_control_and_post_decision_audit(tmp_path):
    import json
    from coop_lab import plugins, protocol
    from coop_lab.workbench import shop_exchange as exchange

    strategy = plugins.register(tmp_path / "strategies", {
        "name": "example", "kind": "python",
        "source": 'def organize(packet):\n    return {"instruction": "", "evidence_ids": [packet["evidence"][0]["id"]]}',
    })
    messages = []

    def transport(payload, context):
        messages.append(json.loads(payload["messages"][1]["content"]))
        return exchange.fixture(payload, context)

    def run():
        return exchange.run_frozen(tmp_path / "job", strategy, 76100, 3, 5,
                                   protocol.default_config(), transport, diagnostics=True)

    report = run()
    assert report == run()
    assert len(messages) == len(report["calls"]) == 15
    for i, row in enumerate(report["rows"]):
        a, b, c, d, silent = messages[i*5:i*5+5]
        assert a == c and "scores" not in a
        assert silent == dict(b, message="") == dict(d, message="")
        assert set(silent) == {"own_record", "next_workload", "message"}
        assert row["arms"]["model_silent"]["sender_receipt"] is None
        assert row["audit"]["best"] == min(row["audit"]["scores"].values())
        for arm in row["arms"].values():
            assert row["audit"]["scores"][arm["rule"]] == arm["result"]["makespan"]
    assert len(report["comparisons"]) == 3
    assert [e["saved"] for e in report["comparisons"][0]["effects"]] == [
        -v for v in report["model_paired_deltas"]]
    assert all(c["better"] + c["worse"] + c["ties"] == 3 for c in report["comparisons"])


def test_rts_postgame_memory_timing_and_isolation(monkeypatch):
    from coop_lab.workbench import rts_exchange as rts
    rounds = [{route: dict(base="small", rotation=i, map="Sk-Rush", game=f"{i}-{route}",
                           winner=1 if route=="generic" and i==0 else 2, seed=i, timeout=False)
               for route in rts.RTS_ROUTES} for i in range(4)]
    spec = dict(panel="test", strategies=dict(name="sample",source=rts.EXAMPLE),
                start="hover", timing="periodic", memory=2)
    original = rts.plugins.run_plugin
    packets = []

    def checked(source, packet):
        assert set(packet["next"]) == {"map","base","rotation"}
        assert all(x["round"] <= packet["own"][-1]["round"] for x in packet["memory"]+packet["evidence"])
        packets.append(packet)
        return original(source,packet)

    monkeypatch.setattr(rts.plugins,"run_plugin",checked)
    result = rts.replay(rounds,spec,lambda _: None)
    groups = result["groups"]
    assert len(packets)==4
    assert groups["silent"]["bytes"]==0
    assert groups["always"]["trace"][1]["route"]=="generic"
    assert groups["custom"]["trace"][1]["route"]=="hover"
    assert [x["trigger"] for x in groups["custom"]["trace"]]==[False,True,False,False]
    assert [len(x["memory"]) for x in groups["always"]["trace"]]==[1,1,0,0]
    assert all(g["trace"][-1]["next"] is None and not g["trace"][-1]["message"] for g in groups.values())
    assert rts.replay(rounds,spec,lambda _:None)==result
    rounds[0]["hover"].update(timeout=True,winner=None)
    spec["timing"]="loss"
    loss=rts.replay(rounds,spec,lambda _:None)["groups"]["custom"]
    assert not loss["trace"][0]["trigger"] and loss["timeouts"]==1


def test_rts_panel_integrity(tmp_path):
    import pytest
    from coop_lab.workbench import rts_exchange as rts
    from coop_lab.workbench.state import State
    state=State(tmp_path)
    folder=state.directory/"rts-panels"
    folder.mkdir()
    (folder/("a"*64+".json")).write_text("[]")
    with pytest.raises(ValueError):
        rts.read_panel(state,"a"*64)
    with pytest.raises(ValueError):
        rts.read_panel(state,"../bad")


def test_agent_dynamic_replay_intervention_and_resume(tmp_path):
    from coop_lab.workbench import rts_agent as a
    cfg=a.protocol.default_config()
    store=a.Store(tmp_path/"trial.sqlite",cfg["budget"])
    caller=a.Caller(cfg,store,transport=a.fixture)
    spec=dict(rounds=4,start="hover",timing="always",memory=3,intervention=2,
              sender=dict(source=a.rts_exchange.EXAMPLE), updater=dict(source=a.MEMORY),
              settings=dict(map="Sk-Rush",bases=["small"]))
    played=[]
    def play(key,ctx,route):
        n=key.split("-")[0]
        assert store.get("locked",n)
        played.append(key)
        return dict(winner=1 if key=="2-generic" else 2,timeout=False)
    def run():
        return a.run(spec,store,caller,None,play,lambda _:None)
    result=run()
    assert len(played)==12 and played[6]=="3-generic"
    assert result["original"][0]==result["remove"][0]
    assert result["original"][1]["next"]=="generic"
    assert result["remove"][1]["next"]=="hover"
    assert result["remove"][1]["removed"]
    assert not result["remove"][1]["memory"]
    assert not any(x["message"] for x in result["silent"])
    for arm in result.values():
        for x in arm[:-1]:
            assert set(x["input"])=={"own","memory","current","next"}
            assert set(x["input"]["next"])=={"map","rotation","base"}
            assert all(m["round"]<=x["own"]["round"] for m in x["memory"])
    count=len(store.calls())
    assert run()==result and len(store.calls())==count and len(played)==12


def test_rts_agent_memory_and_live_gate(tmp_path):
    import pytest
    from coop_lab.workbench import rts_agent as a
    from coop_lab.workbench.state import State
    assert a.update(dict(source=a.MEMORY),[dict(id="x",won=False)],[],{})==[]
    with pytest.raises(ValueError):
        a.update(dict(source='def organize(packet):\n    return {"instruction":"","evidence_ids":["hidden"]}'),[],[],{})
    with pytest.raises(ValueError,match="rts-live"):
        a.freeze(State(tmp_path),dict(mode="history",receiver="live"))


def test_rts_withdrawn_but_filtered_reuses_identical_input(tmp_path):
    from coop_lab.workbench import rts_agent as a
    cfg=a.protocol.default_config()
    store=a.Store(tmp_path/"run.sqlite",cfg["budget"])
    caller=a.Caller(cfg,store,transport=a.fixture)
    spec=dict(rounds=2,start="hover",timing="always",memory=2,intervention=1,
              sender=dict(source='def organize(packet):\n    return {"instruction":"","evidence_ids":[packet["evidence"][0]["id"]]}'),
              updater=dict(source=a.MEMORY),settings=dict(map="Sk-Rush",bases=["small"]))
    rows=a.run(spec,store,caller,None,lambda *_:dict(winner=2,timeout=False),lambda _:None)
    assert rows["remove"][0]["removed"] and rows["remove"][0]["shared_decision"]
    assert rows["original"][0]["message"] and not rows["original"][0]["memory"]
    assert len(store.calls())==2


def test_historical_checkpoint_fork_end_to_end(tmp_path,monkeypatch):
    from coop_lab.workbench import rts_agent as a
    state=State(tmp_path)
    panel=[{route:dict(map="Sk-Rush",rotation=i,base="small",winner=1 if i>=1 and route=="generic" else 2,
                       timeout=False) for route in scenarios.RTS_ROUTES} for i in range(4)]
    monkeypatch.setattr(a.rts_exchange,"read_panel",lambda *_:panel)
    monkeypatch.setattr(a.rts_exchange,"artifact",lambda *_:None)
    strategy=a.plugins.register(tmp_path/"strategies",dict(kind="python",name="sample",source=a.rts_exchange.EXAMPLE))
    base=a.freeze(state,dict(mode="history",receiver="fixture",panel="test",strategy=strategy["id"],
                             rounds=4,start="hover",timing="always",intervention=2))

    def complete(job):
        state.control(job["id"],"start")
        run_worker(tmp_path,once=True,target=job["id"])
        assert state.job(job["id"])["execution_status"]=="succeeded",state.job(job["id"])["error"]
        return a.source_report(state,job["id"])[1]

    original=complete(base)
    folder=state.directory/"jobs"/base["id"]
    def hashes():
        return {name:scenarios.sha(folder/name) for name in ("spec.json","report.json","run.sqlite")}
    before=hashes()
    params=dict(parent=base["id"],branch="original",round=2,replacement="2-turtle")
    for bad in (dict(round=0),dict(round=4),dict(replacement="3-turtle"),dict(replacement="2-hover"),
                dict(branch="nonexistent"),dict(replacement={"won":True})):
        with pytest.raises(ValueError):
            a.fork(state,{**params,**bad})
    child=a.fork(state,params)
    result=complete(child)
    assert result["branches"]["reference"]==original["branches"]["original"]
    new=result["branches"]["fork"]
    assert new[0]==original["branches"]["original"][0]
    assert new[1]["message"][0]["id"]=="2-turtle"
    assert new[1]["before"]==original["branches"]["original"][1]["before"]
    assert result["comparison"]["first_route"]==3
    assert result["comparison"]["wins"]==-1
    assert result["api_cny"]==0 and result["games"]==original["games"]
    for arm in ("original","silent","remove"):
        same=complete(a.fork(state,dict(params,branch=arm,replacement="same")))
        assert not same["calls"] and same["comparison"]["first_route"] is None
        assert same["comparison"]["bytes"]==same["comparison"]["wins"]==0
    nested=complete(a.fork(state,dict(parent=child["id"],branch="fork",round=3,replacement="none")))
    assert nested["branches"]["fork"][:2]==new[:2]
    assert nested["fork"]["source_job"]==base["id"]
    assert hashes()==before
    report=folder/"report.json"
    original["branches"]["original"][1]["message"]=[]
    report.write_text(json.dumps(original),encoding="utf8")
    with pytest.raises(ValueError,match="轨迹"):
        a.fork(state,params)


def test_batch_matched_inputs_masks_cost_repeats_and_resume(tmp_path):
    from coop_lab.workbench import rts_batch as b
    cfg=b.protocol.default_config()
    store=b.Store(tmp_path/"batch.sqlite",cfg["budget"])
    spec=dict(sender={"source":b.agent.rts_exchange.EXAMPLE},live=False,repeats=2,branch="original",parent="test")
    row=dict(input=dict(current="hover",own=[],next=dict(base="small",rotation=2),memory=["future"]),
             before=[],peers=[dict(id="1-generic",route="generic",base="small",rotation=1,won=True,timeout=False)])
    source=dict(branches={"original":[row,{}]},games={"2-generic":dict(winner=1,timeout=False),
                                                        "2-hover":dict(winner=2,timeout=False)})
    seen=[]
    def transport(payload,context):
        packet=json.loads(payload["messages"][1]["content"])
        seen.append(packet)
        assert "future" not in str(packet) and "winner" not in str(packet)
        response=b.fixture(payload,context)
        if len(seen)==1:
            response["choices"][0]["message"]["content"]=json.dumps({"text":"x"*257})
        return response
    caller=b.Caller(cfg,store,transport=transport)
    def evaluate():
        with b.TokenCounter(cfg["tokenizer"]) as counter:
            return b.evaluate(spec,source,store,caller,counter,lambda _:None)
    report=evaluate()
    assert report==evaluate() and len(seen)==26
    assert len(report["comparisons"])==7
    assert sum(t["attempts"] for t in report["totals"].values())==26
    assert report["comparisons"][0]["invalid"]==1
    assert report["rows"][0]["arms"]["full/plugin"]["message_units"]==0
    assert seen[2]=={k:v for k,v in seen[0].items() if k!="preference"}
    assert seen[4]["evidence"][0]["won"] is None
    assert seen[8]["evidence"][0]["base"] is None
    for row in report["rows"]:
        for mask in b.MASKS:
            free,plugin=(row["arms"][mask+"/"+arm] for arm in ("free","plugin"))
            assert free["facts_hash"]==plugin["facts_hash"]
            assert dict(free["receiver_input"],message="")==dict(plugin["receiver_input"],message="")
        assert not row["arms"]["silent"]["receiver_input"]["message"]


def test_live_fork_uses_fresh_control_offline_transport(tmp_path):
    from coop_lab.workbench import rts_agent as a
    cfg=a.protocol.default_config()
    spec=dict(start="hover",timing="always",rounds=3,memory=2,intervention=1,
              settings=dict(map="Sk-Rush",bases=["small"]),sender=dict(source=a.rts_exchange.EXAMPLE),updater=None)
    def play(key,ctx,route):
        return dict(winner=1 if route=="generic" else 2,timeout=False)
    store=a.Store(tmp_path/"parent.sqlite",cfg["budget"])
    baseline=a.run(spec,store,a.Caller(cfg,store,transport=a.fixture),None,play,lambda _:None)["original"]
    child=a.Store(tmp_path/"child.sqlite",cfg["budget"])
    spec.update(live=True,fork=dict(cut=1,policy="original",replacement="none"))
    result=a.run(spec,child,a.Caller(cfg,child,transport=a.fixture),None,play,lambda _:None,baseline)
    assert result["reference"][0]["receipt"]!=baseline[0]["receipt"]
    assert result["reference"][0]["next"]=="generic"
    assert result["fork"][0]["next"]=="hover"
    assert len(child.calls())==4


def test_live_batch_and_branch_freeze_only(tmp_path,monkeypatch):
    from coop_lab.workbench import rts_agent as a, rts_batch as b
    state=State(tmp_path)
    cfg=b.protocol.default_config()
    cfg["pricing_verified"]=True
    source=dict(scenario="rts-agent",live=False,config=cfg,rounds=2,sender=dict(source=a.MEMORY),
                adapter=scenarios.adapter_hash("rts"),plugin=a.sha_plugin())
    report=dict(branches={"original":[dict(peers=[]),{}]})
    monkeypatch.setattr(a,"source_report",lambda *_:(source,report))
    monkeypatch.setattr(a,"load_config",lambda _:cfg)
    monkeypatch.setattr(b,"load_config",lambda _:cfg)
    body=dict(parent="parent",branch="original",round=1,replacement="none",receiver="live")
    job=a.fork(state,body)
    assert job["spec"]["live"] and job["execution_status"]=="idle"
    state.control(job["id"],"start")
    assert state.claim("offline",target=job["id"]) is None
    with pytest.raises(ValueError,match="分词器"):
        b.freeze(state,body)
    assert not (state.directory/"jobs"/job["id"]).exists()


def test_study_root_weighting_and_multiplicity():
    from coop_lab.workbench.study_stats import analyze, grouped, inference, PAIRS
    assert grouped([dict(root="a",case="x",delta=2),dict(root="a",case="x",delta=4),
                    dict(root="a",case="y",delta=1)])=={"a":2}
    assert inference([1]*5)==(None,None)
    assert inference([1]*6)==([1,1],2/64)
    assert inference([0]*6)==([0,0],1)
    rows=[]
    for i in range(6):
        arms={k:dict(valid=True,delivery=True,timeout=False,input={},action=k,
                     score=int(k=="full/plugin")) for pair in PAIRS for k in pair}
        rows.append(dict(case=i,root=i,rep=1,arms=arms))
    result=analyze(rows)
    assert result[0]["adjusted"] is None and result[0]["unstable"]==6
    assert result[1]["adjusted"]==6*2/64
    assert all(c["p"]<=c["adjusted"]<=1 for c in result[1:])


@pytest.mark.parametrize("domain",["shop","cli","rts"])
@pytest.mark.parametrize("model_path",[False,True])
def test_study_shared_evidence_and_restore(tmp_path,domain,monkeypatch,model_path):
    from coop_lab.workbench import study as b
    state=State(tmp_path)
    if domain=="rts":
        peer=dict(route="hover",map="dev",base="small",rotation=0,won=True,timeout=False)
        row=dict(input=dict(next=dict(map="dev",base="small",rotation=1),own=[]),
                 before=[],own=dict(route="generic"),peers=[peer])
        source=dict(branches={"original":[row,{}]},games={"2-"+r:dict(seed=45,timeout=False,winner=1)
                                                        for r in scenarios.RTS_ROUTES})
        monkeypatch.setattr(b.rts_agent,"source_report",lambda *_:({},source))
        monkeypatch.setattr(b.rts_agent,"artifact",lambda *_:None)
    job=b.freeze(state,dict(domain=domain,parent="fixture",receiver="fixture",roots=1,repeats=1))
    spec=job["spec"]
    store=b.Store(tmp_path/"study.sqlite",spec["config"]["budget"])
    sent=[]
    def transport(payload,context):
        packet=json.loads(payload["messages"][1]["content"])
        b.protocol.public_check(packet)
        assert "alternatives" not in packet
        sent.append(packet)
        return b.fixture(payload,context)
    if model_path:
        spec["live"]=True
        spec["config"]["pricing_verified"]=True
        for model in spec["config"]["models"].values():
            model["name"]="offline-model"
    caller=b.Caller(spec["config"],store,live=model_path,transport=transport)
    def run():
        with b.TokenCounter(spec["config"]["tokenizer"]) as counter:
            return b.evaluate(state,spec,store,caller,counter,lambda _:None)
    result=run()
    assert result==run() and len(sent)==(39 if domain=="cli" else 13)
    assert len(result["comparisons"][0]["roots"])==1
    assert result["comparisons"][0]["ci"] is None
    assert len(result["totals"])==7 and (model_path or result["api_cny"]==0)
    assert sent[0]=={k:v for k,v in sent[2].items() if k!="preference"}
    assert all(x["result"] is None for x in sent[4]["evidence"])
    assert all(x["condition"] is None for x in sent[8]["evidence"])
    assert sent[12]["message"]==""
    for row in result["rows"]:
        for arm in row["arms"].values():
            assert arm["score"]==row["alternatives"][arm["action"]]
            assert arm["delivery"] and arm["valid"]


def test_study_interleaved_uncertain(monkeypatch):
    from coop_lab import benchmark
    from coop_lab.workbench.study_stats import PAIRS, analyze
    def measure(state, action, weights, cfg, native):
        assert native and cfg["repeats"]==1
        ms=100 if action=="baseline" else 80
        return dict(status="ok",samples_ms=[ms],median_ms=ms,output=1,wall_seconds=0)
    monkeypatch.setattr(benchmark,"measure",measure)
    result=benchmark.compare({},"x",[1],dict(interleave=True,repeats=5,min_speedup=.05),True)
    assert result["effective"] and len(result["order"])==10
    assert result["order"][:2]==result["order"][2:4][::-1]
    arms={k:dict(action="stop",input={},timeout=False,delivery=True,valid=True,score=0)
          for pair in PAIRS for k in pair}
    arms["full/plugin"].update(unknown=True,action="x")
    rows=[dict(root="a",case="a",rep=1,arms=arms)]
    assert analyze(rows)[0]["bounds"]==[0,100]
    arms["full/free"].update(unknown=True,action="x")
    assert analyze(rows)[0]["bounds"]==[0,0]
    assert analyze(rows)[0]["clean_delta"] is None


def test_study_multimap_isolation(tmp_path,monkeypatch):
    from coop_lab.workbench import study as b
    from rts_lab.warzone import native
    engine=dict(paths=dict(exe="a",mp="b"))
    monkeypatch.setattr(scenarios,"engine_check",lambda *_:engine)
    monkeypatch.setattr(native,"install",lambda *_:("a","b",{}))
    calls=[]
    def run(root,trial,installed):
        calls.append(trial["case"])
        return dict(seed=len(calls),winner=1,timeout=False)
    monkeypatch.setattr(scenarios,"game_trial",run)
    monkeypatch.setattr(scenarios,"finish_rts",lambda r,c,g:g)
    spec=b.freeze(State(tmp_path),dict(domain="rts",receiver="fixture",multi=True,exe="a",mp="b",rotations=2))["spec"]
    store=b.Store(tmp_path/"test.sqlite",spec["config"]["budget"])
    def sample():
        return list(b.native_maps(spec,tmp_path,store,lambda _:None))
    cases=sample()
    assert cases==sample() and len(calls)==24
    assert len({c["root"] for c in cases})==2
    for c in cases:
        assert all(x[1]["map"]==c["root"] and x[1]["rotation"]!=c["target"]["rotation"] for x in c["peers"])
        assert set(c["audit"])==set(scenarios.RTS_ROUTES)
    assert b.cohort(spec)!=b.cohort(dict(spec,repeats=3))


def test_study_unknown_evidence_remains_unknown():
    from coop_lab.workbench.study import fixture
    items=[dict(id=str(i),condition=None,result=dict(effective=x)) for i,x in enumerate([None,False])]
    payload=dict(messages=[{},dict(content=json.dumps(dict(evidence=items)))])
    ans=fixture(payload,{})
    message=json.loads(ans["choices"][0]["message"]["content"])["text"]
    assert json.loads(message)["result"]["effective"] is None


@pytest.mark.parametrize("outliers,expected",[(1,True),(2,None),(9,False)])
def test_paired_timing_gate(monkeypatch,outliers,expected):
    from coop_lab import benchmark
    samples=iter([150]+[101]*outliers+[80]*(10-outliers))
    def measure(state,a,weights,cfg,native):
        t=100 if a=="baseline" else next(samples)
        return dict(status="ok",output=1,median_ms=t,samples_ms=[t],wall_seconds=0)
    monkeypatch.setattr(benchmark,"measure",measure)
    record=benchmark.compare({},"x",[],dict(interleave=True,repeats=10,paired_gate=True,min_speedup=.05),True)
    assert record["effective"] is expected
    assert record["warmup"]["x"]["median_ms"]==150 and len(record["paired_speedups"])==10
    assert record["legacy_unknown"]
    assert record["order"][::2].count("baseline")==5


def test_stop_case_and_placebo(tmp_path,monkeypatch):
    from coop_lab.workbench import study as b
    spec=b.freeze(State(tmp_path),dict(domain="cli",native_cli=True,receiver="fixture",roots=1))["spec"]
    store=b.Store(tmp_path/"test.sqlite",spec["config"]["budget"])
    compare=b.benchmark.compare
    def fast(state,a,w,cfg,native):
        return compare(state,a,w,cfg,False)
    monkeypatch.setattr(b.benchmark,"compare",fast)
    cases=list(b.cases(None,spec,store))
    assert len(cases)==4 and spec["estimate"]["logical_calls_max"]==52
    assert store.get("placebo","dev-root-00")["effective"] is False
    rows=[dict(case=c["id"],audit=b.audit(c,spec)) for c in cases]
    assert b.discrimination(rows*2,"cli")["blocked"]==1
    assert b.discrimination(rows,"cli")["viable"]==3
    spec["live"]=True
    monkeypatch.setattr(b.benchmark,"compare",lambda *a:dict(valid=True,effective=None))
    with pytest.raises(ValueError,match="A/A"):
        list(b.cases(None,spec,b.Store(tmp_path/"bad.sqlite",spec["config"]["budget"])))


def test_rts_timeout_not_win_or_independent_repeat():
    from coop_lab.workbench import study as b
    case=dict(actions=["hover","generic"],audit={a:dict(players={"1":dict(droids=n),"2":dict(droids=5),"3":dict(droids=5)},
               winner=None,timeout=True,end_ms=3600002,seed=n) for n,a in enumerate(["hover","generic"])})
    row=dict(case="m",audit=b.audit(case,dict(domain="rts")))
    d=b.discrimination([row,row],"rts")
    assert d["cases"]==1 and d["timeouts"]==2 and not d["wins"] and not d["separated"]
    assert d["share_spreads"]["m"]>0


def test_cli_standard_library_timing(tmp_path):
    from coop_lab.workbench import study as b
    spec=b.freeze(State(tmp_path),dict(domain="cli",native_cli=True,receiver="fixture",roots=1))["spec"]
    cfg=spec["config"]["benchmark"]
    assert cfg["no_site"] and cfg["paired_gate"]
    state=b.benchmark.cases("dev",1)[0]["visible_state"]
    for action in ("baseline","noop","skip_plugin"):
        measured=b.benchmark.measure(state,action,[1,1,1],dict(cfg,repeats=1),True)
        assert measured["status"]=="ok"
        assert measured["output"]==b.workload.execute(state,action,[1,1,1])
        assert 0<measured["work_ms"][0]<measured["samples_ms"][0]


def test_screen_exclusive_cli(tmp_path,monkeypatch):
    from coop_lab.workbench import study as b
    spec=b.freeze(State(tmp_path),dict(domain="cli",exclusive=True,native_cli=True,receiver="fixture",roots=2))["spec"]
    store=b.Store(tmp_path/"exclusive.sqlite",spec["config"]["budget"])
    compare=b.benchmark.compare
    monkeypatch.setattr(b.benchmark,"compare",lambda state,a,w,cfg,native:compare(state,a,w,cfg,False))
    with b.TokenCounter(spec["config"]["tokenizer"]) as counter:
        result=b.evaluate(None,spec,store,b.Caller(spec["config"],store,transport=b.fixture),counter,lambda _:None)
    assert result["diagnostics"]["blocked"]==2
    check=result["diagnostics"]["screen"]
    assert check["passed"] and check["gap"]==50 and check["visible"]==75
    assert check["fixed"]["stop"]==0 and check["positive"]==2
    for r in result["rows"]:
        assert sum(x["record"].get("valid",False) for x in r["audit"].values())<=1
        assert all("visible" not in a["input"] for a in r["arms"].values())


def test_screen_matrix_crossfit(tmp_path,monkeypatch):
    from coop_lab.workbench import study as b
    engine=dict(paths=dict(exe="a",mp="b"))
    monkeypatch.setattr(scenarios,"engine_check",lambda *_:engine)
    spec=b.freeze(State(tmp_path),dict(domain="rts",multi=True,matrix=True,receiver="fixture",exe="a",mp="b"))["spec"]
    calls=[]
    def run(root,trial,installed):
        c=trial["case"]
        calls.append(c)
        return dict(seed=len(calls),winner=1 if c["routes"][0]==c["routes"][1] else 2,timeout=False)
    monkeypatch.setattr(scenarios,"game_trial",run)
    monkeypatch.setattr(scenarios,"finish_rts",lambda r,c,g:g)
    store=b.Store(tmp_path/"matrix.sqlite",spec["config"]["budget"])
    cases=list(b.matrix_cases(None,spec,tmp_path,store,lambda _:None,None))
    assert len(calls)==24 and len(cases)==8
    assert {c["rotation"] for c in calls}=={0,1}
    assert len({tuple(c["routes"][1:]) for c in calls})==2
    for case in cases:
        for a,old,r in case["peers"]:
            assert old["map"]!=case["root"]
            assert old["opponents"]==case["target"]["opponents"]
            assert old["rotation"]==case["target"]["rotation"]


def test_screen_does_not_reward_oracle_or_unknown():
    from coop_lab.workbench.study import screen
    rows=[dict(root=i,rep=1,visible="a",alternatives={"a":100,"b":0},
               audit={"a":{"record":{}},"b":{"record":{"timeout":True}}}) for i in range(2)]
    gate=dict(min_gap=10,min_positive=2)
    assert screen(rows,gate)["room"]==0
    for i in [0,1]:
        rows.append(dict(root=i,rep=1,visible="b",alternatives={"a":0,"b":100},
                         audit={"a":{"record":{"effective":None}},"b":{"record":{}}}))
    check=screen(rows,gate)
    assert check["gap"]==50 and check["lower"]==0 and not check["passed"]


def test_split_cli_identifiability_and_resume(tmp_path,monkeypatch):
    from coop_lab.workbench import study as b
    state=State(tmp_path)
    body=dict(domain="cli",receiver="fixture",roots=1,repeats=1,distributed=True,native_cli=True)
    with pytest.raises(ValueError):
        b.freeze(state,dict(body,exclusive=True))
    spec=b.freeze(state,body)["spec"]
    store=b.Store(tmp_path/"split.sqlite",spec["config"]["budget"])
    original=b.benchmark.compare
    seen=[]
    def fast(state,action,w,cfg,native):
        seen.append((action,cfg["repeats"]))
        return original(state,action,w,cfg,False)
    monkeypatch.setattr(b.benchmark,"compare",fast)
    def run():
        with b.TokenCounter(spec["config"]["tokenizer"]) as counter:
            return b.evaluate(state,spec,store,b.Caller(spec["config"],store,transport=b.fixture),counter,lambda _:None)
    r=run()
    assert run()==r and len(seen)==13 and seen[0]==("noop",40)
    d=r["diagnostics"]["split"]
    assert d["ceiling"]==d["sender_ceiling"]==25 and d["groups"]==4
    assert d["rates"]["silent"]==25 and d["calibrated"]
    assert len(r["calls"])==208 and r["api_cny"]==0
    for arm in ("free","plugin"):
        assert d["rates"]["full/"+arm]==100
        for mask in ("no_condition","no_result"):
            assert d["rates"][mask+"/"+arm]==25
    for row in r["rows"]:
        arms=row["arms"]
        assert all(a["valid"] and a["delivery"] and a["message_units"]<=256 for a in arms.values())
        assert arms["full/free"]["sender_facts"]==arms["full/plugin"]["sender_facts"]
        assert arms["full/free"]["sender_facts"]["target"]["environment"] not in list("ABCD")
        assert set(arms["silent"]["input"]["target"])=={"environment"}
        assert not arms["silent"]["sender_receipt"]
    spec["live"]=True
    monkeypatch.setattr(b.benchmark,"compare",lambda *a:dict(valid=True,effective=None))
    with pytest.raises(ValueError):
        list(b.split_cli.cases(spec,b.Store(tmp_path/"bad.sqlite",spec["config"]["budget"]),lambda _:None))


@pytest.mark.parametrize("below,expected",[(26,None),(27,False)])
def test_split_cli_placebo_boundary(monkeypatch,below,expected):
    from coop_lab import benchmark
    samples=iter([100]+[101]*below+[80]*(40-below))
    def measure(state,a,weights,cfg,native):
        t=100 if a=="baseline" else next(samples)
        return dict(status="ok",output=1,median_ms=t,samples_ms=[t],wall_seconds=0)
    monkeypatch.setattr(benchmark,"measure",measure)
    record=benchmark.compare({},"noop",[],dict(interleave=True,repeats=40,paired_gate=True,min_speedup=.05),True)
    assert record["effective"] is expected
