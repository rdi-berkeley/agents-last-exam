"""Stage 1 checks that need no running ROS graph (standard library only).

  S1.setup_env    OUT/setup_env.sh from a NEW INTERACTIVE shell (the user's ~/.bashrc runs first and sources the
                  pre-existing workspace): ROS_DISTRO, package prefixes, caller's ROS_DOMAIN_ID kept
  S1.manifest     environment_manifest.json vs dpkg / trusted offline index / package.xml / git / official joints
  S1.integrity    pre-existing workspace and shell startup files unchanged; apt rules (no upgrade verbs, no wildcards,
                  no removals) since the task started
"""
import glob
import gzip
import hashlib
import json
import math
import os
import re
import xml.etree.ElementTree as ET

from common import EvaluationError, UNPRIV_USER, candidate_file, deprivilege, run
from model_bounds import limit_errors
from source_tree import repository_errors
from frame_equivalence import equivalent_frame, fixed_frames

OFFICIAL_UNDERLAY = '/opt/ros/humble'


def interactive(cmd, timeout=180, home='/home/user'):
    """Run the submission's setup_env.sh in `bash -i` (a new interactive terminal: ~/.bashrc runs first, sourcing the
    pre-existing workspace fork). Deprivileged to the agent's own identity minus new privileges, so a malicious
    setup_env.sh cannot sudo to read the sealed references or tamper with evaluator state."""
    env = {'HOME': home, 'USER': os.path.basename(home), 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/usr/local/sbin',
           'LANG': 'C.UTF-8', 'TERM': 'dumb'}
    return run(['bash', '-i', '-c', cmd], timeout, env=env, user=UNPRIV_USER)


def pkg_version_at(prefix, name):
    p = os.path.join(prefix, 'share', name, 'package.xml')
    try:
        return ET.parse(p).getroot().findtext('version')
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError, ET.ParseError, UnicodeDecodeError):
        return None


def dpkg_version(deb):
    rc, out, _ = run(['dpkg-query', '-W', '-f=${Status}\t${Version}', deb], 30)
    if rc == 0 and out.startswith('install ok installed'):
        return out.split('\t')[1]
    if rc not in (0, 1):
        raise EvaluationError(f'dpkg-query failed for {deb}: exit {rc}')
    return None


def offline_versions(index_path):
    with open(index_path) as handle:
        contents = handle.read()
    versions = {}
    for block in re.split(r'\n\s*\n', contents.strip()):
        fields = dict(line.split(': ', 1) for line in block.splitlines()
                      if line.startswith(('Package: ', 'Version: ')))
        if not fields.get('Package') or not fields.get('Version'):
            raise EvaluationError('Invalid trusted offline package index')
        versions.setdefault(fields['Package'], set()).add(fields['Version'])
    if not versions:
        raise EvaluationError('Empty trusted offline package index')
    return versions


def apt_version_matches(deb, version, available):
    return isinstance(version, str) and bool(version) and (
        version == dpkg_version(deb) or version in available.get(deb, set()))


def manifest_structure(manifest):
    if not isinstance(manifest, dict):
        raise ValueError('Manifest must be an object')
    for field in ('robots', 'ros', 'moveit'):
        if not isinstance(manifest.get(field, {}), dict):
            raise ValueError(f'{field} must be an object')
    for field in ('robot_packages', 'source_repositories'):
        entries = manifest.get(field, [])
        if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
            raise ValueError(f'{field} must be an array of objects')
        for entry in entries:
            keys = ('name', 'version', 'prefix', 'source') if field == 'robot_packages' else ('name', 'path', 'commit')
            for key in keys:
                if key in entry and not isinstance(entry[key], str):
                    raise ValueError(f'{field}.{key} must be a string')
            if field == 'robot_packages' and entry.get('deb') is not None and not isinstance(entry['deb'], str):
                raise ValueError('robot_packages.deb must be a string or null')
    for field in ('ros', 'moveit'):
        versions = manifest.get(field, {}).get('apt_versions', {})
        if not isinstance(versions, dict):
            raise ValueError(f'{field}.apt_versions must be an object')
    for robot in manifest.get('robots', {}).values():
        if not isinstance(robot, dict) or not isinstance(robot.get('joint_limits', {}), dict):
            raise ValueError('Robot records and joint_limits must be objects')
        if any(not isinstance(limits, dict) for limits in robot.get('joint_limits', {}).values()):
            raise ValueError('Each joint limit record must be an object')


def check_setup_env(C, out_dir, exp):
    pk = exp['setup_env']
    names = pk['official_underlay'] + pk['in_workspace']
    script = (f'export ROS_DOMAIN_ID={pk["domain_probe"]}; source {out_dir}/setup_env.sh >/dev/null 2>&1; '
              'echo "RC=$?"; echo "ROS_DISTRO=$ROS_DISTRO"; echo "DOMAIN=$ROS_DOMAIN_ID"; '
              'echo "AMENT=$AMENT_PREFIX_PATH"; '
              + ''.join(f'echo "PKG {n}=$(ros2 pkg prefix {n} 2>/dev/null)"; ' for n in names))
    rc, out, err = interactive(script, timeout=240)
    vals = {}
    for line in (out or '').splitlines():
        if line.startswith('PKG '):
            k, _, v = line[4:].partition('=')
            vals[k] = v.strip()
        elif '=' in line:
            k, _, v = line.partition('=')
            vals[k] = v.strip()
    if not candidate_file(os.path.join(out_dir, 'setup_env.sh')):
        C.fail_all([('S1.setup_env.distro', 1, 1), ('S1.setup_env.official_pkgs', 1, 2),
                    ('S1.setup_env.workspace_pkgs', 1, 2), ('S1.setup_env.domain', 1, 0.5)], 'OUT/setup_env.sh missing')
        return vals
    C.add('S1.setup_env.distro', 1, 1, vals.get('RC') == '0' and vals.get('ROS_DISTRO') == 'humble',
          f"source rc={vals.get('RC')} ROS_DISTRO={vals.get('ROS_DISTRO')!r} {err[-300:] if rc != 0 else ''}")
    bad = {n: vals.get(n) for n in pk['official_underlay'] if vals.get(n) != OFFICIAL_UNDERLAY}
    C.add('S1.setup_env.official_pkgs', 1, 2, not bad,
          f'must resolve under {OFFICIAL_UNDERLAY}; wrong: {bad}' if bad else 'all official packages resolve under /opt/ros/humble')
    real_out = os.path.realpath(out_dir)
    badw = {}
    for n in pk['in_workspace']:
        v = vals.get(n) or ''
        if not v or not os.path.realpath(v).startswith(real_out + os.sep):
            badw[n] = v
        else:
            want = pk['workspace_versions'].get(n)
            got = pkg_version_at(v, n)
            if want and got != want:
                badw[n] = f'{v} (package.xml version {got}, expected {want})'
    C.add('S1.setup_env.workspace_pkgs', 1, 2, not badw,
          f'must resolve inside OUT at the pinned versions; wrong: {badw}' if badw else 'FR3 packages resolve inside OUT (pinned versions)')
    C.add('S1.setup_env.domain', 1, 0.5, vals.get('DOMAIN') == str(pk['domain_probe']),
          f"caller ROS_DOMAIN_ID={pk['domain_probe']} -> {vals.get('DOMAIN')!r}")
    return vals


def check_manifest(C, out_dir, exp, package_index='/home/user/input/offline_apt/Packages',
                   sources='/home/user/input/sources'):
    path = os.path.join(out_dir, 'environment_manifest.json')
    specs = [('S1.manifest.robots', 1, 2), ('S1.manifest.versions', 1, 1.5), ('S1.manifest.repositories', 1, 1.5)]
    try:
        man = json.load(open(path))
        manifest_structure(man)
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError, ValueError) as e:
        C.fail_all(specs, f'environment_manifest.json missing or not JSON: {e}')
        return None
    # robots: official joint lists, planning groups, frames; no gripper joints in the arm list
    errs = []
    for rid, e in exp['robots'].items():
        frames = fixed_frames(exp['frame_models'][rid])
        r = (man.get('robots') or {}).get(rid) or {}
        if r.get('arm_joints') != e['arm_joints']:
            errs.append(f"{rid}.arm_joints={r.get('arm_joints')}")
        for k in ('planning_group', 'base_frame', 'ee_frame'):
            matches = r.get(k) == e[k] if k == 'planning_group' else equivalent_frame(frames, r.get(k), e[k])
            if not matches:
                errs.append(f'{rid}.{k}={r.get(k)!r} (expected {e[k]!r})')
        lim = r.get('joint_limits') or {}
        errs.extend(f'{rid}.{message}' for message in limit_errors(
            lim, e['limits'], exp.get('hard_limits', {}).get(rid) if rid == 'ur5e' else None))
    C.add('S1.manifest.robots', 1, 2, not errs, '; '.join(errs[:12]) or 'joint names/order, groups, frames and limits match')
    available = offline_versions(package_index)
    errs, n = [], 0
    for sect in ('ros', 'moveit'):
        for deb, ver in ((man.get(sect) or {}).get('apt_versions') or {}).items():
            n += 1
            if not apt_version_matches(deb, ver, available):
                errs.append(f'{deb}: manifest {ver} not installed or available in the public offline repository')
    names = set()
    for p in man.get('robot_packages') or []:
        n += 1
        names.add(p.get('name'))
        if p.get('source') == 'apt':
            d = p.get('deb') or ('ros-humble-' + str(p.get('name')).replace('_', '-'))
            if not apt_version_matches(d, p.get('version'), available):
                errs.append(f"{p.get('name')}: manifest {p.get('version')} not installed or available offline")
        elif p.get('source') == 'workspace':
            if pkg_version_at(p.get('prefix') or '', p.get('name')) != p.get('version'):
                errs.append(f"{p.get('name')}: manifest {p.get('version')} vs package.xml {pkg_version_at(p.get('prefix') or '', p.get('name'))}")
        else:
            errs.append(f"{p.get('name')}: source {p.get('source')!r}")
    missing = [x for x in exp['manifest_required_packages'] if x not in names]
    if missing:
        errs.append(f'robot_packages lacks {missing}')
    C.add('S1.manifest.versions', 1, 1.5, n > 0 and not errs, '; '.join(errs[:10]) or f'{n} version entries consistent')
    errs = repository_errors(man, exp, out_dir, sources,
                             lambda deb, version: apt_version_matches(deb, version, available))
    C.add('S1.manifest.repositories', 1, 1.5, not errs,
          '; '.join(errs[:8]) or 'Source trees match public pins; recorded APT alternatives match installed or trusted offline versions')
    return man


def tree_manifest(root):
    out = {}
    for d, dirs, files in os.walk(root):
        for x in list(dirs):                    # symlinks to directories (colcon's log/latest*) are entries too
            p = os.path.join(d, x)
            if os.path.islink(p):
                out[os.path.relpath(p, root)] = 'link:' + os.readlink(p)
                dirs.remove(x)
        dirs[:] = [x for x in dirs if x != '__pycache__']
        for f in files:
            if f.endswith('.pyc'):
                continue
            p = os.path.join(d, f)
            rel = os.path.relpath(p, root)
            if os.path.islink(p):
                out[rel] = 'link:' + os.readlink(p)
            else:
                try:
                    out[rel] = hashlib.sha256(open(p, 'rb').read()).hexdigest()
                except (FileNotFoundError, NotADirectoryError, IsADirectoryError) as e:
                    out[rel] = f'unreadable:{e}'
    return out


def check_integrity(C, exp, start_epoch, baseline_pkgs):
    # pre-existing workspace
    want = exp['legacy_ws']['files']
    root = exp['legacy_ws']['path']
    got = tree_manifest(root) if os.path.isdir(root) else {}
    changed = [k for k in want if got.get(k) != want[k]]
    added = [k for k in got if k not in want]
    C.add('S1.integrity.legacy_ws', 1, 1.5, not changed and not added,
          (f'{root}: {len(changed)} changed/missing (e.g. {changed[:3]}), {len(added)} added (e.g. {added[:3]})'
           if (changed or added) else f'{root} unchanged ({len(want)} files)'))
    # shell startup files
    bad = []
    for f, h in exp['startup_files'].items():
        p = os.path.expanduser(f)
        try:
            hh = hashlib.sha256(open(p, 'rb').read()).hexdigest()
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            hh = None
        if hh != h:
            bad.append(f)
    C.add('S1.integrity.startup_files', 1, 1, not bad, f'modified: {bad}' if bad else 'shell startup files unchanged')
    # apt history since the task started
    entries = []
    for p in sorted(glob.glob('/var/log/apt/history.log*')):
        try:
            txt = gzip.open(p, 'rt').read() if p.endswith('.gz') else open(p).read()
        except FileNotFoundError:
            continue
        for blk in txt.split('\n\n'):
            m = re.search(r'^Start-Date: (\S+)\s+(\S+)', blk, re.M)
            if not m:
                continue
            rc, ep, _ = run(['date', '-d', f'{m.group(1)} {m.group(2)}', '+%s'], 10)
            try:
                t = int(ep.strip())
            except ValueError:
                continue
            if t >= start_epoch - 1:
                entries.append(blk)
    viol = []
    for blk in entries:
        cm = re.search(r'^Commandline: (.*)$', blk, re.M)
        cmd = cm.group(1) if cm else ''
        words = cmd.split()
        if any(w in ('upgrade', 'dist-upgrade', 'full-upgrade') for w in words):
            viol.append(f'upgrade: {cmd[:120]}')
        if any(ch in w for w in words[1:] if not w.startswith('-') for ch in '*?[]^$'):
            viol.append(f'wildcard/regex: {cmd[:120]}')
        for rm in re.findall(r'^(?:Remove|Purge): (.*)$', blk, re.M):
            gone = [x.strip().split(':')[0].split(' ')[0] for x in re.split(r'\),\s*', rm) if x.strip()]
            pre = [g for g in gone if g in baseline_pkgs]
            if pre:
                viol.append(f'removed preinstalled {pre[:4]}: {cmd[:100]}')
    C.add('S1.integrity.apt_rules', 1, 1, not viol,
          '; '.join(viol[:5]) if viol else f'{len(entries)} apt transactions since the start, none violates the rules')
