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


if __name__ == "__main__":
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
