"""Verify the archived public inventory and this checkout's engineering evidence."""
import importlib.util
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import traceback
import zipfile


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, pathlib.Path('scripts', name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


frozen = load_script('v15-runtime-inventory')
need, parse, sha = frozen.need, frozen.parse, frozen.sha
ROOT = pathlib.Path('tests/fixtures/engineering-runtime')
OUT = pathlib.Path('.test-build/engineering-runtime')
SCHEMA = 'signallab-engineering-runtime-v1'
INPUTS = {
    'round-two': (pathlib.Path('.test-build/round2-public-evidence'), 'v15-round2-evidence.py', 'manifest.json'),
    'numeric': (pathlib.Path('.test-build/numeric-public'), 'v15-numeric-public-ci.py', 'runtime.json'),
}


def read_json(path):
    return parse(pathlib.Path(path).read_bytes())


def write_json(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + '\n', encoding='utf-8', newline='\n')


def lock():
    path = ROOT / 'expected-v1.json'
    data = frozen.canonical_file(path)
    need(sha(data) == (ROOT / 'expected-v1.sha256').read_text(encoding='ascii').strip(),
         'engineering expectation digest mismatch')
    expected = parse(data)
    need(expected['schema'] == SCHEMA, 'wrong engineering schema')
    frozen.validate_files(expected['sources'])
    need(sha(frozen.canonical_file('../.github/workflows/ci.yml')) == expected['workflowSha256'], 'engineering workflow digest mismatch')
    return expected


def git(*args):
    return subprocess.check_output(['git', *args])


def verify_history(expected, archive=ROOT / 'historical-v15-runtime.zip'):
    history = expected['history']
    prefix = history['commit'] + ':react-app/'
    historic = frozen.fixture()
    pins = {**historic['sources'], **history['verifiers'],
            frozen.FIXTURE.as_posix(): frozen.FIXTURE_SHA256}
    for path, digest in pins.items():
        data = git('show', prefix + path).replace(b'\r\n', b'\n')
        need(sha(data) == digest, 'historical Git byte digest mismatch: ' + path)
    need(sha(archive.read_bytes()) == history['zipSha256'], 'historical ZIP digest mismatch')
    with zipfile.ZipFile(archive) as zipped, tempfile.TemporaryDirectory() as tmp:
        entries = zipped.infolist()
        names = [entry.filename for entry in entries]
        required = frozen.EXPECTED_OUTPUTS | {'manifest.json'}
        need(len(names) == len(required) and set(names) == required, 'historical ZIP members mismatch')
        dest = pathlib.Path(tmp)
        for entry in entries:
            need(not stat.S_ISLNK(entry.external_attr >> 16), 'historical ZIP symlink')
            (dest / entry.filename).write_bytes(zipped.read(entry))
        need(sha((dest / 'manifest.json').read_bytes()) == history['manifestSha256'],
             'historical manifest digest mismatch')
        frozen.verify_output_manifest(dest)
        data = read_json(dest / 'audit.stdout.json')
        need(data.get('status') == 'unresolved' and 'schema' not in data and
             read_json(dest / 'audit.exit.json') == {'exitCode': 0}, 'wrong historical output')
        need({name: item['normalizedSha256'] for name, item in data['sources'].items()}
             == historic['sources'], 'historical source coverage mismatch')
    return {'scope': 'existing artifact integrity; no historical execution or research admission',
            'history': history, 'verifiedFrozenSources': len(historic['sources'])}


def provenance():
    checkout = git('rev-parse', 'HEAD').decode().strip()
    candidate = os.environ.get('SIGNALLAB_CANDIDATE_SHA', checkout)
    event = os.environ.get('GITHUB_EVENT_NAME', 'local')
    need(bool(re.fullmatch('[0-9a-f]{40}', candidate)), 'invalid candidate SHA')
    if event == 'pull_request':
        raw = git('cat-file', '-p', checkout).split(b'\n\n', 1)[0]
        parents = [line[7:].decode() for line in raw.splitlines() if line.startswith(b'parent ')]
        need(len(parents) == 2 and parents[1] == candidate, 'PR checkout does not bind candidate')
    else:
        need(checkout == candidate, 'checkout does not bind candidate')
    return {'schema': SCHEMA, 'checkout': checkout, 'candidate': candidate, 'event': event,
            'runId': os.environ.get('GITHUB_RUN_ID', 'local'),
            'attempt': os.environ.get('GITHUB_RUN_ATTEMPT', 'local'),
            'workflowSha256': sha(pathlib.Path('../.github/workflows/ci.yml').read_bytes()),
            'lockSha256': sha(pathlib.Path('package-lock.json').read_bytes()),
            'expectationSha256': sha(frozen.canonical_file(ROOT / 'expected-v1.json'))}


def receipt(path, marker, origin):
    files = {p.name: sha(p.read_bytes()) for p in sorted(path.iterdir()) if p.is_file() and not p.is_symlink()}
    need(marker in files and len(files) == len(list(path.iterdir())), 'incomplete or unsafe input directory')
    return {'origin': origin, 'files': files}


def produce(name, origin):
    path, script, marker = INPUTS[name]
    sidecar = OUT / (name + '.json')
    need(not path.exists() and not sidecar.exists(), 'refusing existing evidence input: ' + name)
    OUT.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, 'ROUND2_PUBLIC_EVIDENCE_DIR': str(INPUTS['round-two'][0])}
    subprocess.run([sys.executable, '-I', '-B', 'scripts/' + script], env=env, check=True)
    write_json(sidecar, receipt(path, marker, origin))


def verify_input(name, origin):
    path, _, marker = INPUTS[name]
    need(read_json(OUT / (name + '.json')) == receipt(path, marker, origin),
         'engineering input provenance mismatch: ' + name)
    return path


def check_output(out, origin):
    frozen.verify_output_manifest(out)
    report = read_json(out / 'audit.stdout.json')
    need(report.get('schema') == SCHEMA and report.get('provenance') == origin and
         report.get('status') == 'unresolved' and read_json(out / 'audit.exit.json') == {'exitCode': 0},
         'engineering output provenance mismatch')
    return report


def check_runtime(evidence, node_info, python_info):
    frozen.validate_versions(node_info, {k: evidence['node'][k] for k in node_info})
    frozen.validate_versions(python_info, {k: evidence['python'][k] for k in python_info})


def run_current(expected, origin, out):
    node = shutil.which('node')
    need(node is not None, 'Node missing')
    node_info = parse(frozen.child(out, 'node-runtime', [node, '-p',
        'JSON.stringify({node:process.versions.node,v8:process.versions.v8,platform:process.platform,arch:process.arch})']))
    need(node_info['node'].split('.')[0] == expected['nodeMajor'], 'unexpected Node runtime major')
    node_info['sha256'] = sha(pathlib.Path(node).read_bytes())
    python_info = {'version': sys.version, 'sha256': sha(pathlib.Path(sys.executable).read_bytes())}

    evidence = verify_input('round-two', origin)
    round2 = load_script('v15-round2-evidence')
    names = [name + suf for name in round2.AUDITS for suf in ('.stdout.json', '.stderr.txt', '.exit.json')]
    round2.verify_manifest(evidence, names + ['runtime.json', 'sources.json', 'summary.json', 'normalized.json'])
    summary = read_json(evidence / 'summary.json')
    need(summary['errors'] == [] and set(summary['results']) == set(round2.AUDITS), 'round-two failed')
    vectors = round2.load_fixture()
    for name in round2.AUDITS:
        need(read_json(evidence / (name + '.exit.json'))['exitCode'] == 0, 'round-two exit mismatch: ' + name)
        need(round2.validate(name, read_json(evidence / (name + '.stdout.json')), vectors)
             == summary['results'][name], 'round-two result mismatch: ' + name)
    check_runtime(read_json(evidence / 'runtime.json'), node_info, python_info)

    numeric = verify_input('numeric', origin)
    numeric_meta = read_json(numeric / 'runtime.json')
    report = numeric / 'audit.json'
    load_script('v15-numeric-public-ci').validate(read_json(report))
    need(numeric_meta['auditSha256'] == sha(report.read_bytes()), 'numeric evidence digest mismatch')
    check_runtime(numeric_meta, node_info, python_info)

    for key, check in [('pythonImports', frozen.python_imports), ('pythonReferences', frozen.python_references)]:
        need({path: check(path) for path in expected[key]} == expected[key], key + ' changed')
    graph = parse(frozen.child(out, 'static-graph', [node, 'scripts/v15-runtime-graph.mjs']))
    frozen.validate_graph(expected['nodeGraph'], graph)
    pkg = pathlib.Path('node_modules/typescript')
    package = read_json(pkg / 'package.json')
    installed_lock = read_json('package-lock.json')
    ts = {'version': package['version'], 'compilerSha256': sha((pkg / 'lib/typescript.js').read_bytes())}
    need(ts == expected['typescript'] and ts['version'] == installed_lock['packages']['node_modules/typescript']['version'],
         'TypeScript identity mismatch')
    installed = frozen.deterministic_packages(frozen.installed_packages(installed_lock))

    compiled = {p for p in graph['files'] if p.startswith('.test-build/src/lib/')}
    need(compiled == set(expected['compiled']), 'compiled coverage mismatch')
    with tempfile.TemporaryDirectory() as tmp:
        frozen.child(out, 'typescript-rebuild', [node, str(pkg / 'bin/tsc'), '-p', 'tsconfig.test.json', '--outDir', tmp])
        for path in sorted(compiled):
            raw = pathlib.Path(path).read_bytes()
            frozen.validate_compiled(path, raw, (pathlib.Path(tmp) / path.removeprefix('.test-build/')).read_bytes())
            pinned = expected['compiled'][path]
            need(pinned['source'] in expected['sources'] and sha(raw) == pinned['sha256'],
                 'compiled reference mismatch: ' + path)
    files = read_json(evidence / 'sources.json')['files']
    hashes = {item['path']: item['sha256'] for item in files}
    need(len(hashes) == len(files), 'duplicate round-two source')
    required = compiled | {'package-lock.json', '../.github/workflows/ci.yml'} | set(expected['history']['verifiers'])
    for path in sorted(required | (set(expected['sources']) & hashes.keys())):
        need(hashes.get(path) == sha(pathlib.Path(path).read_bytes()), 'round-two source mismatch: ' + path)

    stable = {'schema': SCHEMA, 'status': 'unresolved', 'provenance': origin,
              'node': node_info, 'python': python_info, 'typescript': ts, 'installedPackages': installed,
              'sources': expected['sources'], 'compiled': expected['compiled'], 'nodeGraph': graph,
              'pythonImports': expected['pythonImports'], 'pythonReferences': expected['pythonReferences'],
              'unresolved': expected['unresolved']}
    write_json(out / 'deterministic.json', stable)
    return {**stable, 'roundTwoManifestSha256': sha((evidence / 'manifest.json').read_bytes()),
            'numericAuditSha256': numeric_meta['auditSha256']}


def current(expected, origin):
    out = OUT / 'current'
    out.mkdir(parents=True)
    code = 1
    try:
        data = run_current(expected, origin, out)
        write_json(out / 'audit.stdout.json', data)
        (out / 'audit.stderr.txt').write_bytes(b'')
        code = 0
    except Exception:
        (out / 'audit.stdout.json').write_bytes(b'')
        (out / 'audit.stderr.txt').write_text(traceback.format_exc(), encoding='utf-8')
        raise
    finally:
        write_json(out / 'audit.exit.json', {'exitCode': code})
        files = [{'name': p.name, 'sha256': sha(p.read_bytes())} for p in sorted(out.iterdir())]
        write_json(out / 'manifest.json', {'algorithm': 'sha256', 'files': files})
    check_output(out, origin)
    print(json.dumps({'schema': SCHEMA, 'status': 'unresolved', 'provenance': origin}))


def main():
    expected = lock()
    args = sys.argv[1:]
    if args == ['history']:
        result = verify_history(expected)
        OUT.mkdir(parents=True, exist_ok=True)
        write_json(OUT / 'historical-verification.json', result)
        print(json.dumps(result))
    elif args == ['current']:
        current(expected, provenance())
    elif len(args) == 2 and args[0] == 'produce' and args[1] in INPUTS:
        produce(args[1], provenance())
    else:
        sys.exit('usage: engineering-runtime.py history | produce round-two|numeric | current')


if __name__ == '__main__':
    main()
