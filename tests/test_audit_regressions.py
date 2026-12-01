import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def test_gui_missing_dependencies_gives_helpful_error():
    env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'))
    result = subprocess.run(
        [sys.executable, '-S', '-c', 'import leanux.app'],
        env=env, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode != 0
    assert 'PyGObject' in result.stderr
    assert 'Traceback' not in result.stderr


def test_benchmark_keeps_runs_and_does_not_pass_key_as_argument(tmp_path):
    binaries = tmp_path / 'bin'
    binaries.mkdir()
    jq = binaries / 'jq'
    jq.write_text('#!/bin/bash\nif [[ "$1" == -e ]]; then exit 0; fi\necho test\n')
    jq.chmod(0o755)
    curl = binaries / 'curl'
    curl.write_text('''#!/bin/bash
printf '%s\\n' "$@" >> "$ARGS_FILE"
while (($#)); do
  if [[ "$1" == -o ]]; then shift; printf '{}' > "$1"; fi
  shift
done
cat > "$HEADER_FILE"
printf '200\\t0.1'
''')
    curl.chmod(0o755)
    env = dict(os.environ, PATH=f'{binaries}:/usr/bin:/bin',
               GROQ_API_KEY='test-secret-123', ARGS_FILE=str(tmp_path / 'args'),
               HEADER_FILE=str(tmp_path / 'headers'))
    for _ in range(2):
        subprocess.run(['bash', str(ROOT / 'benchmark-models.sh')], cwd=tmp_path,
                       env=env, capture_output=True, text=True, timeout=20, check=True)
    runs = list((tmp_path / 'benchmark-results').iterdir())
    assert len(runs) == 2
    assert all((run / 'results.csv').is_file() for run in runs)
    assert 'test-secret-123' not in (tmp_path / 'args').read_text()
    assert (tmp_path / 'headers').read_text() == 'Authorization: Bearer test-secret-123\n'
