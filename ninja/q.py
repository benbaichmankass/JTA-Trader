import sqlite3
c=sqlite3.connect('file:C:/Home/Bentzi/.broker/ninja/dbcopy/NinjaTrader.sqlite?mode=ro',uri=True)
for (n,) in c.execute("select name from sqlite_master where type='table'"):
    k=c.execute('select count(*) from "%s"'%n).fetchone()[0]
    print(n,k)
for t in ('Orders','Executions','Positions'):
    try:
        cols=[r[1] for r in c.execute('pragma table_info("%s")'%t)]
        print(t,cols[:18])
        for r in c.execute('select * from "%s" order by rowid desc limit 5'%t): print(r)
    except Exception as e: print(t,'ERR',e)
