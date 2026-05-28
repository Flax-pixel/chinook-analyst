import sqlite3
import pandas as pd
import os

# Load the SQL file into an in-memory SQLite database
with open('/Users/flax/python/chinook-analyst/Chinook_Sqlite.sql', 'r') as f:
    sql = f.read()

conn = sqlite3.connect('chinook.db')
conn.executescript(sql)

# Export each table to a CSV
os.makedirs('share/csvs', exist_ok=True)

tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()

for (table,) in tables:
    df = pd.read_sql(f"SELECT * FROM {table}", conn)
    df.to_csv(f'csvs/{table}.csv', index=False)
    print(f"Exported {table} → {len(df)} rows")

conn.close()
print("Done")