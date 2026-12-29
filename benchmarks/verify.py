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


if __name__ == "__main__":
    inventory = records("inventory")
    print("日志", len(inventory), "会话", total(inventory, "sessions"), "压缩", total(inventory, "compactions"))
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
