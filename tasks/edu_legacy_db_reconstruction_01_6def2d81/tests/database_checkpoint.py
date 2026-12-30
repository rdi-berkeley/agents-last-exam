from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
from uuid import uuid4


def client(binary, database):
    return ['/usr/bin/' + binary, '--no-defaults', '--protocol=tcp',
            '--host=' + os.environ['EDUDB_HOST'], '--port=' + os.environ['EDUDB_PORT'],
            '--user=' + os.environ['EDUDB_USER'], '--default-character-set=utf8mb4', database]


def checked_process(command, **kwargs):
    from audit import InspectionFailure

    try:
        subprocess.run(command, env=dict(os.environ, MYSQL_PWD=os.environ['EDUDB_PASSWORD']),
                       stderr=subprocess.PIPE, timeout=180, check=True, **kwargs)
    except (OSError, subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
        raise InspectionFailure('Verifier database checkpoint/restore failed') from error


@contextmanager
def restored_prestate(database, evidence):
    from audit import InspectionFailure, connect, schema_inventory
    from authorization_checks import database_fingerprint

    if not re.fullmatch('edu_rem_[a-z0-9_]+', database):
        raise ValueError('Unsafe verifier database name')
    with connect() as connection, connection.cursor() as cursor:
        cursor.execute('SELECT SCHEMA_NAME FROM information_schema.schemata WHERE SCHEMA_NAME=%s', (database,))
        exists = bool(cursor.fetchone())
        if exists:
            cursor.execute('SHOW CREATE DATABASE `' + database + '`')
            create = cursor.fetchone()['Create Database']
    before = schema_inventory(database)
    fingerprint = database_fingerprint(database) if exists else None
    backup = Path('work/sql_checkpoints').resolve() / (uuid4().hex + '.sql')
    backup.parent.mkdir(parents=True, exist_ok=True)
    if exists:
        command = client('mysqldump', database)
        command[-1:-1] = ['--single-transaction', '--skip-lock-tables', '--set-gtid-purged=OFF',
                          '--column-statistics=0', '--routines', '--events', '--triggers',
                          '--hex-blob', '--no-tablespaces']
        with backup.open('wb') as stream:
            checked_process(command, stdout=stream)
        evidence.update(backup_sha256=sha256(backup.read_bytes()).hexdigest(), backup_bytes=backup.stat().st_size)
    evidence.update(database=database, existed=exists, restored=False)
    try:
        yield
    finally:
        with connect() as connection, connection.cursor() as cursor:
            cursor.execute('DROP DATABASE IF EXISTS `' + database + '`')
            if exists:
                cursor.execute(create)
        if exists:
            with backup.open('rb') as stream:
                checked_process(client('mysql', database), stdin=stream, stdout=subprocess.PIPE)
        if schema_inventory(database) != before or (exists and database_fingerprint(database) != fingerprint):
            raise InspectionFailure('Independent SQL probe did not restore the exact schema and row prestate')
        evidence['restored'] = True
        if backup.exists():
            backup.unlink()
