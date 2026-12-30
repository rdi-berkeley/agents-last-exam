from pathlib import Path
import hashlib
import importlib.util
import json
import math
import socket
import ssl
import subprocess
import tempfile
import time
import zipfile


def assert_offline():
    reachable = []
    acknowledged = False
    for address, hostname in [('1.1.1.1', 'cloudflare-dns.com'), ('8.8.8.8', 'dns.google')]:
        detail = {'address': address}
        try:
            connection = socket.create_connection((address, 443), timeout=2)
        except OSError as blocked:
            detail['tcp'] = type(blocked).__name__
        else:
            acknowledged = True
            detail['tcp'] = 'acknowledged'
            try:
                with ssl.create_default_context().wrap_socket(connection, server_hostname=hostname) as secure:
                    detail['tls'] = secure.version()
                    reachable.append(address + ': TLS handshake completed')
            except ssl.SSLEOFError:
                detail['tls'] = 'blocked: EOF before handshake'
            except ssl.SSLError as response:
                detail['tls'] = type(response).__name__
                reachable.append(address + ': TLS peer responded')
            except OSError as blocked:
                detail['tls'] = type(blocked).__name__
            finally:
                connection.close()
        try:
            with socket.create_connection((address, 80), timeout=2) as plain:
                plain.sendall(('HEAD / HTTP/1.0\r\nHost: ' + hostname + '\r\n\r\n').encode('ascii'))
                payload = plain.recv(512)
                detail['http_response_bytes'] = len(payload)
                if payload:
                    reachable.append(address + ': HTTP data returned')
        except OSError as blocked:
            detail['http_head'] = type(blocked).__name__
        print('ISOLATION_PROBE ' + json.dumps(detail), flush=True)
    if acknowledged:
        try:
            with socket.create_connection(('203.0.113.1', 443), timeout=2):
                print('ISOLATION_DIAGNOSTIC TEST-NET-3 is also acknowledged; TCP acknowledgment is not an end-to-end reachability test', flush=True)
        except OSError as blocked:
            print('ISOLATION_DIAGNOSTIC TEST-NET-3 ' + type(blocked).__name__, flush=True)
    if reachable:
        raise RuntimeError('Offline admission failed: ' + '; '.join(reachable) + '. No deliverables exported.')


def main():
    assert_offline()
    jar = Path('/home/user/otolith_inputs/tools/ij.jar')
    with tempfile.TemporaryDirectory(prefix='otolith-oracle-') as scratch:
        source = Path('assets/PointExchange.java').resolve()
        command = ['java', '-Xmx512m', '-Djava.awt.headless=true', '-cp', str(jar), str(source)]
        readback = subprocess.run(command + ['read', str(Path('assets/winter_zones.zip').resolve())],
                                  capture_output=True, text=True, check=True, timeout=60)
        lines = readback.stdout.splitlines()
        assert len(lines) == 16 and not readback.stderr
        rows = ['specimen,x,y']
        for line in lines:
            name, *coordinates = line.split('\t')
            assert coordinates
            rows.extend(name[:-4] + ',' + coordinate for coordinate in coordinates)
        assert len(rows) == 100
        points = Path(scratch) / 'roundtrip.csv'
        points.write_text('\n'.join(rows) + '\n')
        rewritten = Path(scratch) / 'roundtrip.zip'
        subprocess.run(command + ['write', str(points), str(rewritten)], check=True, timeout=60)
        reread = subprocess.run(command + ['read', str(rewritten)], capture_output=True,
                                text=True, check=True, timeout=60)
        assert reread.stdout == readback.stdout and not reread.stderr
    with zipfile.ZipFile('assets/winter_zones.zip') as archive:
        assert len(archive.namelist()) == 16
    print('External HTTP/TLS transport blocked; ImageJ decoded and re-encoded all 16 reference ROIs / 99 points.')
    spec = importlib.util.spec_from_file_location('scoring', Path('assets/scoring.py').resolve())
    scoring = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scoring)
    expert_spec = importlib.util.spec_from_file_location('expert_score', Path('assets/score.py').resolve())
    expert = importlib.util.module_from_spec(expert_spec)
    expert_spec.loader.exec_module(expert)
    with tempfile.TemporaryDirectory(prefix='otolith-cases-') as scratch:
        with zipfile.ZipFile('assets/check-cases.zip') as archive:
            archive.extractall(scratch)
        cases = json.loads((Path(scratch) / 'manifest.json').read_text())
        for case in cases:
            folder = Path(scratch) / case['id']
            digest = hashlib.sha256()
            for path in sorted(folder.rglob('*')):
                if path.is_file():
                    digest.update(str(path.relative_to(folder)).encode() + b'\0' + path.read_bytes())
            assert digest.hexdigest() == case['content_sha256']
            started = time.monotonic()
            actual = scoring.evaluate(folder, Path('assets/reference.json'), jar,
                                      Path('assets/NativePoints.java').resolve())
            elapsed = time.monotonic() - started
            result = {'id': case['id'], 'content_sha256': digest.hexdigest(),
                      'expected': case['expected'], 'actual': actual['rewards'],
                      'seconds': elapsed, 'method': 'full production evaluate with real ImageJ',
                      'passed': all(math.isclose(actual['rewards'][key], expected, abs_tol=1e-10)
                                    for key, expected in case['expected'].items())}
            if case['id'] in {'fully_correct', 'shifted_within_band', 'neutral_added', 'large_native_inventory'}:
                expert_result = expert.score(folder, Path('/home/user/otolith_inputs'))
                result['expert_score_100'] = expert_result['score_100']
                assert math.isclose(actual['rewards']['overall'] * 100,
                                    expert_result['score_100'], abs_tol=1e-8), result
            print('NATIVE_CHECK ' + json.dumps(result), flush=True)
            assert result['passed'], result
            if case['id'] == 'large_native_inventory':
                assert elapsed < 100, 'Full inspection must stay well under half the 300s verify timeout'


if __name__ == '__main__':
    main()
