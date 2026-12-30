import io
import gzip
import os
import re
import shutil
import subprocess
import zlib
from pathlib import Path, PurePosixPath, PureWindowsPath
from xml.etree import ElementTree

import nibabel as nib
import nrrd
import numpy as np

from core import CandidateError, read_text, require, sha


class NativeToolError(RuntimeError):
    def __init__(self, name, command, cause, completed=None):
        evidence = completed if completed is not None else cause
        self.command = command
        self.returncode = getattr(evidence, 'returncode', None)
        self.stdout = getattr(evidence, 'stdout', None)
        self.stderr = getattr(evidence, 'stderr', None)
        super().__init__(f'Native {name} failed: command={command!r}; '
                         f'returncode={self.returncode}; cause={cause!r}; '
                         f'stdout={self.stdout!r}; stderr={self.stderr!r}')


def run_native(arguments, records, name, timeout=60):
    command = [str(value) for value in arguments]
    try:
        completed = subprocess.run(command, cwd=records,
                                   env={**os.environ, 'TMPDIR': str(records), 'TMP': str(records), 'TEMP': str(records)},
                                   capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NativeToolError(name, command, error) from error
    try:
        (records / (name + '.log')).write_bytes(completed.stdout + completed.stderr)
    except OSError as error:
        raise NativeToolError(name, command, error, completed) from error
    try:
        completed.check_returncode()
    except subprocess.CalledProcessError as error:
        raise NativeToolError(name, command, error) from error
    return completed.stdout.decode(errors='replace')


def parse_workspace(path):
    text = read_text(path)
    external = re.search(r'<!DOCTYPE[^>]*\s(?:SYSTEM|PUBLIC)\s', text, flags=re.IGNORECASE)
    require('<!ENTITY' not in text.upper() and not external, 'External XML references not permitted')
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as error:
        raise CandidateError('Malformed workspace XML') from error
    require(root.tag == 'registry', 'Workspace registry root')

    def entries(node):
        result = {}
        for child in node.findall('entry'):
            key = child.get('key')
            require(key not in result, 'Duplicate registry key')
            result[key] = child.get('value')
        return result

    def location(value):
        require(isinstance(value, str), 'Missing workspace path')
        return PureWindowsPath(value) if PureWindowsPath(value).drive or '\\' in value else PurePosixPath(value)

    top = entries(root)
    save = location(top.get('SaveLocation'))
    require('..' not in save.parts, 'SaveLocation traverses directories')
    layers = root.findall("folder[@key='Layers']/folder")
    require(len(layers) == 2, 'Exactly two workspace layers required')
    for layer, key, role, filename in zip(layers, ('Layer[000]', 'Layer[001]'),
                                         ('MainRole', 'SegmentationRole'),
                                         ('mri.nii.gz', 'final_labels.nii.gz'), strict=True):
        data = entries(layer)
        actual = location(data.get('AbsolutePath'))
        require(layer.get('key') == key and data.get('Role') == role, 'Layer order or role')
        require(actual.name == filename and '..' not in actual.parts and
                (str(actual.parent) == '.' or actual.parent == save), 'Layers must be direct co-located paths')
    require(not any('transform' in node.get('key', '').lower() for node in root.iter()), 'Workspace image transformation')
    table = layers[0].find(".//folder[@key='LabelTable']")
    require(table is not None, 'Missing label palette')
    palette = {}
    for element in table.findall('folder'):
        data = entries(element)
        require(data.get('Index') not in palette, 'Duplicate palette index')
        palette[data.get('Index')] = data
    require(set(palette) - {'0'} == {'1', '2', '3'}, 'Palette labels')
    for code, name in (('1', 'Peripheral Zone'), ('2', 'Transition Zone'), ('3', 'Urethral Corridor')):
        data = palette[code]
        require(data.get('Label') == name, 'Supplied label identity differs')
    if '0' in palette:
        require(palette['0'].get('Label') == 'Clear Label', 'Clear label name')
    return root


def workspace(folder, records, manifest):
    require(sha(folder / 'mri.nii.gz') == manifest['mri_sha256'], 'Original MRI bytes differ')
    parse_workspace(folder / 'final.itksnap')
    relocated = records / 'relocated'
    relocated.mkdir()
    for name in ('final.itksnap', 'mri.nii.gz', 'final_labels.nii.gz'):
        shutil.copyfile(folder / name, relocated / name)
    text = run_native(['itksnap-wt', '-i', relocated / 'final.itksnap', '-layers-list'], records, 'workspace_reopen')
    normalized = text.replace('\\', '/')
    require(all(str(relocated / filename) in normalized for filename in ('mri.nii.gz', 'final_labels.nii.gz')),
            'Native relocation did not bind both copied companion files')


def parse_exchange(path, labels, source):
    stream = io.BytesIO(path.read_bytes())
    try:
        header = nrrd.read_header(stream)
        require('data file' not in header and 'datafile' not in header, 'NRRD must embed data')
        require(header.get('dimension') == 3 and tuple(header['sizes']) == source.shape, 'NRRD scalar 3D native shape')
        if 'kinds' in header:
            require(all(value in ('domain', 'space') for value in header['kinds']), 'NRRD scalar spatial axes')
        data = nrrd.read_data(header, stream, index_order='F')
    except (nrrd.NRRDError, ValueError, KeyError, EOFError, gzip.BadGzipFile, zlib.error) as error:
        if isinstance(error, CandidateError):
            raise
        raise CandidateError('Unreadable embedded scalar NRRD') from error
    require(np.array_equal(data, labels), 'NRRD sample mismatch')
    return header


def exchange(folder, labels, source, records):
    parse_exchange(folder / 'final_labels.nrrd', labels, source)
    reopened = records / 'nrrd_reopened.nii.gz'
    run_native(['c3d', folder / 'final_labels.nrrd', '-o', reopened], records, 'nrrd_reopen')
    image = nib.load(reopened)
    require(image.shape == source.shape and np.allclose(image.affine, source.affine, atol=1e-4, rtol=0)
            and np.array_equal(np.asarray(image.dataobj), labels), 'Convert3D NRRD geometry or sample mismatch')


def native_available():
    for command in ('itksnap-wt', 'c3d'):
        if shutil.which(command) is None:
            raise RuntimeError(f'Missing evaluator dependency {command}')
