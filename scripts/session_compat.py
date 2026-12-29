#!/usr/bin/env python3
"""session_compat.py — 把 Telethon 1.44 生成的 .session 转成 1.42 可读的副本。

背景：Telethon 1.44 的 sessions 表多一列 tmp_auth_key（6 列，version=8），
而 AstrBot 容器内是 Telethon 1.42（5 列，version=7）；直接使用会报
``ValueError: too many values to unpack (expected 5)``。

用法（在 AstrBot 容器内）：
    docker exec astrbot python /AstrBot/data/plugins/astrbot_plugin_music_source/scripts/session_compat.py \\
        --src /AstrBot/data/plugin_data/astrbot_plugin_music_source/music_user.session \\
        --dst /AstrBot/data/plugin_data/astrbot_plugin_music_source/music_user.t142.session

只会读取 src、写入 dst；不会改动原 session，也不输出任何密钥内容。
"""
import argparse
import os
import sqlite3


def convert(src: str, dst: str) -> None:
    if os.path.exists(dst):
        os.remove(dst)
    s = sqlite3.connect(src)
    d = sqlite3.connect(dst)
    try:
        d.execute("CREATE TABLE version (version integer primary key)")
        d.execute(
            "CREATE TABLE sessions (dc_id integer primary key, server_address text, "
            "port integer, auth_key blob, takeout_id integer)"
        )
        d.execute(
            "CREATE TABLE entities (id integer primary key, hash integer not null, "
            "username text, phone integer, name text, date integer)"
        )
        d.execute(
            "CREATE TABLE sent_files (md5_digest blob, file_size integer, type integer, "
            "id integer, hash integer, primary key(md5_digest, file_size, type))"
        )
        d.execute(
            "CREATE TABLE update_state (id integer primary key, pts integer, qts integer, "
            "date integer, seq integer)"
        )
        cols = [r[1] for r in s.execute("PRAGMA table_info(sessions)")]
        row = list(s.execute("select dc_id, server_address, port, auth_key, takeout_id from sessions limit 1"))
        if not row:
            raise SystemExit("source session has no sessions row")
        r = list(row[0])
        d.execute("insert into sessions values (?,?,?,?,?)", r)
        for t in ("entities", "sent_files", "update_state"):
            rows = list(s.execute(f"select * from {t}"))
            if rows:
                ph = ",".join("?" * len(rows[0]))
                d.executemany(f"insert into {t} values ({ph})", rows)
        d.execute("insert into version values (7)")
        d.commit()
    finally:
        d.close()
        s.close()
    os.chmod(dst, 0o600)
    print(f"ok: {src} ({len(cols)} cols) -> {dst} (1.42 schema, 5 cols, version=7)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", required=True)
    a = ap.parse_args()
    convert(a.src, a.dst)


if __name__ == "__main__":
    main()
