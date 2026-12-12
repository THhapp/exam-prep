"""One local course. IDs are stable, presentation numbers are not keys."""

import json
import sqlite3
from pathlib import Path

DDL = """
pragma user_version=2;
create table records(
 id text primary key, kind text not null, body text not null check(json_valid(body))
);
create table slots(
 id text primary key, round_id text references records, part text not null,
 action text references records, body text not null, unique(round_id,part,action)
);
create table attempts(
 seq integer primary key, round_id text unique references records
);
create table responses(
 attempt integer references attempts, part text, body text not null,
 primary key(attempt,part)
);
create table judgements(
 seq integer primary key, attempt integer references attempts, slot text references slots,
 previous integer unique references judgements, body text not null
);
create unique index first_grade on judgements(attempt,slot) where previous is null;
"""


def connect(path, init=False, write=False):
    path = Path(path).resolve()
    if init:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=False)
    db = sqlite3.connect(
        path.as_uri() + ("?mode=rw" if write or init else "?mode=ro"), uri=True
    )
    db.execute("pragma foreign_keys=on")
    if init:
        db.executescript(DDL)
    if db.execute("pragma user_version").fetchone()[0] != 2:
        db.close()
        raise ValueError("未知或旧版课程库，请在新位置 init")
    return db


def dump(x):
    return json.dumps(x, ensure_ascii=False, allow_nan=False)


class Store:
    def __init__(self, db):
        self.db = db

    def all(self, kind):
        return [
            dict(json.loads(b), id=i)
            for i, b in self.db.execute(
                "select id,body from records where kind=? order by rowid", (kind,)
            )
        ]

    def get(self, key, kind):
        row = self.db.execute(
            "select body from records where id=? and kind=?", (key, kind)
        ).fetchone()
        if not row:
            raise ValueError(f"找不到 {kind} {key}")
        return dict(json.loads(row[0]), id=key)

    def add(self, kind, prefix, data):
        n = self.db.execute(
            "select count(*) from records where kind=?", (kind,)
        ).fetchone()[0]
        key = prefix + str(n + 1)
        self.db.execute("insert into records values(?,?,?)", (key, kind, dump(data)))
        return key

    def update(self, key, data):
        self.db.execute("update records set body=? where id=?", (dump(data), key))

    def slots(self, rid):
        return [
            dict(json.loads(b), id=i, part=p, action=a)
            for i, p, a, b in self.db.execute(
                "select id,part,action,body from slots where round_id=? order by rowid",
                (rid,),
            )
        ]

    def responses(self, seq):
        return {
            p: json.loads(b)
            for p, b in self.db.execute(
                "select part,body from responses where attempt=?", (seq,)
            )
        }

    def history(self):
        rows = self.db.execute("""
            select j.seq,j.attempt,j.slot,j.previous,j.body,s.action,s.part,s.body,s.round_id
            from judgements j join slots s on s.id=j.slot order by j.attempt,j.seq
        """)
        return [
            dict(
                json.loads(plan) | json.loads(body),
                id=f"j{i}",
                order=t,
                slot=s,
                previous=prev,
                action=a,
                part=p,
                round=r,
            )
            for i, t, s, prev, body, a, p, plan, r in rows
        ]

    def current(self):
        rows = self.history()
        old = {j["previous"] for j in rows}
        return [j for j in rows if int(j["id"][1:]) not in old]
