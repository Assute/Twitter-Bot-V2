# -*- coding: utf-8 -*-
import sys, io, sqlite3
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

# 使用 data/bot.db
conn = sqlite3.connect("data/bot.db")
cursor = conn.cursor()

cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = cursor.fetchall()
print(f"数据库表: {[t[0] for t in tables]}")

for table in tables:
    table_name = table[0]
    cursor.execute(f"SELECT * FROM {table_name} LIMIT 10")
    rows = cursor.fetchall()
    print(f"\n{table_name}: {len(rows)} 行")
    for row in rows:
        print(f"  {row}")

conn.close()
