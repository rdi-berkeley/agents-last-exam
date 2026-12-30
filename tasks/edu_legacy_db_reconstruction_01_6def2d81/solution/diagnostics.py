from contextlib import contextmanager

import pymysql

from database import connect


@contextmanager
def write_fault(control, observations):
    original = pymysql.connections.Connection.commit
    fired = False

    def commit(connection):
        nonlocal fired
        if fired:
            return original(connection)
        fired = True
        if control['point'] == 'after_commit':
            original(connection)
            observations.append({'point': 'after_commit', 'server_commit': 'completed', 'mysql_code': 2013})
            raise pymysql.OperationalError(2013, 'Injected lost COMMIT acknowledgment')
        observations.append({'point': 'before_commit', 'server_commit': 'not issued', 'mysql_code': 1213})
        raise pymysql.OperationalError(1213, 'Injected retryable transaction rollback')

    pymysql.connections.Connection.commit = commit
    try:
        yield
    finally:
        pymysql.connections.Connection.commit = original


def identity_status(database, arguments):
    with connect(database, dictionary=True) as connection, connection.cursor() as cursor:
        cursor.execute('SELECT personId,username,personStatus,deletedAt FROM person WHERE personId=%s', (arguments['personId'],))
        person = cursor.fetchone()
        cursor.execute('SELECT enrollmentId,personId,studentNo,validFrom,validTo FROM enrollmentIdentity WHERE personId=%s',
                       (arguments['personId'],))
        enrollments = cursor.fetchall()
        roles = {}
        for table in ('student', 'teacher', 'administrator', 'activeAccount'):
            cursor.execute('SELECT COUNT(*) AS total FROM ' + table + ' WHERE personId=%s', (arguments['personId'],))
            roles[table] = cursor.fetchone()['total']
    return {'person': person, 'enrollments': enrollments, 'roles': roles}


def legacy_fixture(database, arguments):
    person = arguments['personId']
    tag = arguments['tag']
    with connect(database, dictionary=True) as connection, connection.cursor() as cursor:
        if arguments['action'] == 'seed':
            cursor.execute('INSERT IGNORE INTO administrator(personId) VALUES(%s)', (person,))
            cursor.executemany('INSERT INTO teacherPhone(personId,phone) VALUES(%s,%s)',
                               [(person, value) for value in arguments['phones']])
            cursor.executemany('INSERT INTO teacherAddress(personId,address) VALUES(%s,%s)',
                               [(person, value) for value in arguments['addresses']])
            permissions = {}
            for role_code, permission_codes in arguments['roles'].items():
                cursor.execute('INSERT INTO role(roleCode,roleName) VALUES(%s,%s)', (role_code, role_code))
                role_id = cursor.lastrowid
                cursor.execute('INSERT INTO administratorRole(personId,roleId) VALUES(%s,%s)', (person, role_id))
                for code in permission_codes:
                    if code not in permissions:
                        cursor.execute('INSERT INTO permission(permissionCode,permissionName) VALUES(%s,%s)', (code, code))
                        permissions[code] = cursor.lastrowid
                    cursor.execute('INSERT INTO rolePermission(roleId,permissionId) VALUES(%s,%s)', (role_id, permissions[code]))
            cursor.execute("INSERT INTO systemLog(targetTable,targetId,action,loggedAt) VALUES "
                           "('teacher',%s,'VIEW',NOW()-INTERVAL 8 YEAR),('teacher',%s,'VIEW',NOW()-INTERVAL 1 YEAR)",
                           (tag + '-old', tag + '-recent'))
            connection.commit()
        cursor.execute('SELECT phone FROM teacherPhone WHERE personId=%s ORDER BY phone', (person,))
        phones = [row['phone'] for row in cursor.fetchall()]
        cursor.execute('SELECT address FROM teacherAddress WHERE personId=%s ORDER BY address', (person,))
        addresses = [row['address'] for row in cursor.fetchall()]
        cursor.execute('SELECT roleCode,permissionCode FROM administratorRole assignment JOIN role role_definition USING(roleId) '
                       'JOIN rolePermission grant_entry USING(roleId) JOIN permission permission_definition USING(permissionId) '
                       'WHERE assignment.personId=%s ORDER BY roleCode,permissionCode', (person,))
        permissions = cursor.fetchall()
        cursor.execute('SELECT targetId FROM v_audit_retention WHERE targetId IN (%s,%s) ORDER BY targetId',
                       (tag + '-old', tag + '-recent'))
        audit = [row['targetId'] for row in cursor.fetchall()]
        cursor.execute('SELECT college_record.collegeId,college_record.deanId,teacher_record.collegeId AS teacherCollege FROM college college_record '
                       'JOIN teacher teacher_record ON college_record.deanId=teacher_record.personId ORDER BY college_record.collegeId')
        organization = cursor.fetchall()
    return {'phones': phones, 'addresses': addresses, 'permissions': permissions,
            'audit_retained': audit, 'organization': organization}
