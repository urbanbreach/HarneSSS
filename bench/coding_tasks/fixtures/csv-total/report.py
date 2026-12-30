import csv

with open("sales.csv", newline="") as handle:
    rows = list(csv.DictReader(handle))

print("total=" + "".join(row["amount"] for row in rows))
