import argparse
import json
import os
from pathlib import Path
import subprocess
import time

import pymysql


def start(root):
    root.mkdir(parents=True, exist_ok=True)
    data = root / 'data'
    config = root / 'my.cnf'
    config.write_text('[mysqld]\nuser=root\nbind-address=127.0.0.1\nport=33307\n'
                      f'datadir={data}\nsocket={root}/mysql.sock\npid-file={root}/mysql.pid\n'
                      f'log-error={root}/mysql.log\nlower_case_table_names=1\n'
                      'mysqlx=0\ninnodb_buffer_pool_size=268435456\nmax_connections=80\n'
                      'default-time-zone=+08:00\ncharacter-set-server=utf8mb4\n'
                      'collation-server=utf8mb4_0900_ai_ci\n')
    if not data.exists():
        subprocess.run(['mysqld', f'--defaults-file={config}', '--initialize-insecure'], check=True, timeout=120)
    with (root / 'launcher.log').open('ab') as log:
        process = subprocess.Popen(['mysqld', f'--defaults-file={config}'], stdout=log, stderr=log, start_new_session=True)
    for attempt in range(120):
        if process.poll() is not None:
            raise RuntimeError(f'MySQL exited: {(root / "mysql.log").read_text()}')
        try:
            connection = pymysql.connect(unix_socket=str(root / 'mysql.sock'), user='root')
        except pymysql.OperationalError as error:
            if error.args[0] not in (2002, 2003):
                raise
            time.sleep(0.5)
            continue
        with connection, connection.cursor() as cursor:
            cursor.execute("CREATE USER IF NOT EXISTS 'edu'@'127.0.0.1' IDENTIFIED BY 'local-task-only'")
            cursor.execute("GRANT ALL PRIVILEGES ON *.* TO 'edu'@'127.0.0.1' WITH GRANT OPTION")
        break
    else:
        raise RuntimeError('MySQL startup timeout')
    variables = {'EDUDB_HOST': '127.0.0.1', 'EDUDB_PORT': '33307', 'EDUDB_USER': 'edu',
                 'EDUDB_PASSWORD': 'local-task-only', 'EDUDB_MYSQL': '/usr/bin/mysql', 'EDUDB_ISOLATED': '1'}
    env = root.parent / 'mysql.env'
    env.write_text('\n'.join(f'export {key}={value}' for key, value in variables.items()) + '\n')
    env.chmod(0o644)
    return variables


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['start'])
    parser.add_argument('--root', type=Path, required=True)
    args = parser.parse_args()
    start(args.root)
