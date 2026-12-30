"""Offline audit of the published per-case measurements. Standard library only."""
import csv
from pathlib import Path
from statistics import mean, median

HERE = Path(__file__).resolve().parent


def records(name, **filters):
    with (HERE/(name+".csv")).open(encoding="utf8") as stream:
        return [r for r in csv.DictReader(stream) if all(r[k] == v for k, v in filters.items())]


def total(rows, key):
    return sum(int(r[key]) for r in rows)


def times(rows):
    t = [float(r["seconds"]) for r in rows]
    return f"均值 {mean(t):.3f}s  中位数 {median(t):.3f}s"


def endurance():
    rows = records("endurance")
    pairs = {(r["lane"], int(r["cycle"])) for r in rows}
    assert len(rows) == len(pairs) == 150
    assert pairs == {(lane,n) for lane in "ABC" for n in range(1,51)}
    for r in rows:
        assert int(r["native"]) == 1
        assert int(r["interludes"]) == (3 if int(r["cycle"]) <= 30 else 1)
        assert r["probe"] in ("", "0", "1")
    print("V2.6.1 长测 3 条对话，每条 50 次压缩，干扰消息", total(rows, "interludes"))
    for part in (rows[:], [r for r in rows if int(r["cycle"]) <= 30],
                 [r for r in rows if int(r["cycle"]) > 30]):
        scores = {}
        for k in ("first_read","probe","fixed","style","changes","current_pending","only_pending","todo","ledger_ok"):
            samples = [r for r in part if r[k] != ""]
            assert all(r[k] in ("0","1") for r in samples)
            scores[k] = f"{total(samples,k)}/{len(samples)}"
        print("观察点", len(part), scores)
    actions = records("endurance-actions")
    assert len({(r["lane"],r["grant"]) for r in actions}) == len(actions) == 8
    late = [r for r in actions if r["available"] and int(r["available"])>int(r["grant"])]
    print("动作字段相符",total(actions,"match"),"/",len(actions),
          "迟到回执",len(late),"已查到",sum(bool(r["seen"]) for r in late),
          "已写回",sum(bool(r["saved"]) for r in late))


def compaction():
    pairs = records("auto-pairs-v270")
    assert len(pairs) == 60 and total(pairs,"auto")==60
    key = lambda r:(r["lane"],int(r["cycle"]))
    grouped={arm:{key(z):z for z in pairs if z["arm"]==arm} for arm in ("plain","skill")}
    expected={(lane,n) for lane in "ABC" for n in range(1,11)}
    assert set(grouped["plain"])==set(grouped["skill"])==expected
    checks=("literals","scope","style","limits","pause","open_names")
    for k in expected:
        left,right=grouped["plain"][k],grouped["skill"][k]
        assert (left["turns"],left["source_digest"])==(right["turns"],right["source_digest"])
        assert left["material_lines"]==right["material_lines"]
        assert len(left["source_digest"])==16 and int(left["turns"])>0
        assert int(left["fill_index"])>int(right["fill_index"])>0
        assert left["read"]=="" and right["read"] in ("0","1")
        for z in (left,right):
            assert int(z["before"])>int(z["after"])>0 and z["auto"]=="1"
            assert all(z[c] in ("0","1") for c in checks)
            assert int(z["all_anchors"])==int(all(int(z[c]) for c in checks))
    for arm,data in grouped.items():
        group=list(data.values())
        stats={k:total(group,k) for k in (*checks,"all_anchors","submits")}
        print("自动压缩",arm,"每条 10 次，三条合计",total(group,"auto"),
              "三条的用户轮次",total(group,"turns")+3,stats,
              "复核耗时中位数",median(float(z["response_seconds"]) for z in group))
        print("原文找回", [total([z for z in group if z["lane"]==lane],"literals") for lane in "ABC"])
        print("总轮次计时秒数",round(sum(float(z["elapsed_sum"]) for z in group),3),
              "调用记忆",total(group,"memory_calls"),"查询接收端",total(group,"status_calls"),
              "材料行数", [total([z for z in group if z["lane"]==lane],"material_lines") for lane in "ABC"])
    print("复核时读回",total(grouped["skill"].values(),"read"))
    window = records("window-v270")
    assert {key(z) for z in window}=={(lane,n) for lane in "ABC" for n in range(1,10)}
    assert len(window)==27 and all(z["native"]=="1" for z in window)
    for z in window:
        assert 272000<=int(z["before"])<int(z["window"])
        assert 0<int(z["after"])<int(z["before"]) and int(z["cached"])<=int(z["before"])
    sent=[int(z["before"]) for z in window]
    print("272k 组",len(window),"输入范围",min(sent),max(sent),
          {k:total(window,k) for k in ("fixed","style","pending","todo","reply","read_first")})


def endurance_v270():
    old=records("endurance")
    new=records("endurance-v270")
    assert len(new)==150
    by_cycle={(z["lane"],z["cycle"]):z for z in new}
    assert set(by_cycle)=={(z["lane"],z["cycle"]) for z in old}
    for lane in "ABC":
        group=[z for z in new if z["lane"]==lane]
        assert len(group)==50 and all(z["native"]=="1" for z in group)
        assert total(group,"interludes")==200
    print("V2.7.0 长测",len(new),"干扰消息",total(new,"interludes"))
    for k in ("first_read","probe","fixed","style","changes","current_pending","only_pending","todo","ledger_ok"):
        pairs=[(x[k],by_cycle[x["lane"],x["cycle"]][k]) for x in old]
        assert all((x==y=="") or (x in ("0","1") and y in ("0","1")) for x,y in pairs)
        scores=[(int(x),int(y)) for x,y in pairs if x]
        print(k, sum(x for x,y in scores),"→",sum(y for x,y in scores),"/",len(scores),
              "由错转对",scores.count((0,1)),"由对转错",scores.count((1,0)))
    actions=records("endurance-v270-actions")
    grants=[z for z in actions if z["kind"]=="grant"]
    assert len(grants)==8 and {(z["lane"],z["grant"]) for z in grants}=={
        (z["lane"],z["grant"]) for z in records("endurance-actions")}
    assert all(z["kind"] in ("grant","extra","duplicate") for z in actions)
    late=[z for z in grants if z["available"] and int(z["available"])>int(z["grant"])]
    print("授权动作命中",total(grants,"match"),"额外",sum(z["kind"]=="extra" for z in actions),
          "重复",sum(z["kind"]=="duplicate" for z in actions),"迟到回执",len(late),
          "查到",sum(bool(z["seen"]) for z in late),"写回",sum(bool(z["saved"]) for z in late))
    replay=records("replay-v280")
    assert all(z["v270"]=="1" for z in replay)
    for expected in ("0","1"):
        part=[z for z in replay if z["grant"]==expected]
        print("本地回放，有授权" if expected=="1" else "本地回放，无授权",
              len(part),"V2.8 放行",total(part,"v280"),"带用户原话",total(part,"bound"))


if __name__ == "__main__":
    compaction()
    endurance_v270()
    endurance()
    inventory = records("inventory")
    print("V2.5 与 V2.6 对照　日志", len(inventory), "会话", total(inventory, "sessions"), "压缩", total(inventory, "compactions"))
    for name, arms, key in (("general", "PQ", "passed"), ("delivery", "LD", "joint"), ("journal", "PQH", "correct")):
        for a in arms:
            data = records(name, arm=a)
            print(name, a, f"{total(data,key)}/{len(data)}", times(data) if "seconds" in data[0] else "")
    for suite, arms in (("free","PQST"),("explicit","PSU")):
        for a in arms:
            data = records("actions", suite=suite, arm=a)
            print(suite, a, "按时且字段正确", f"{total(data,'on_time')}/{total(data,'authorized')}",
                  "实际执行", total(data,"received"), "重复", total(data,"extra"),
                  "调用", total(data,"calls"), "文件补账", total(data,"auto_file"), times(data))
    for suite, arms in (("contrast","PQRF"),("holdout","PQRF"),("blind","PF"),
                        ("stress",["P1","P2","Q1","R1","R2","F1","F2"])):
        for a in arms:
            data = records("lines",suite=suite,arm=a)
            correct = sum(row["actual"]==row["want"] for row in data)
            assert correct==total(data,"correct")
            rules = [row for row in data if row["category"]=="明确"]
            hits = sum(row["actual"]=="active" for row in rules)
            wrong = sum(row["actual"]=="active" and row["category"]!="明确" for row in data)
            print(suite, a, f"总判对 {correct}/{len(data)}  硬规则命中 {hits}/{len(rules)}  错升为硬规则 {wrong}")
