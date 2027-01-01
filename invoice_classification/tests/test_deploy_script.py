from pathlib import Path


def test_the_generated_run_script_marks_the_start_and_identifies_before_extracting():
    text = (Path(__file__).parent.parent / 'deploy.sh').read_text()
    script = text.split("<<'SCRIPTEOF'", 1)[1].split('SCRIPTEOF', 1)[0]
    assert 'export HIO_RUN_STARTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"' in script
    assert script.index('HIO_RUN_STARTED_AT') < script.index('classifier.py process')
    assert 'classifier.py process "$SOURCE_DIR" --upload --no-drain' in script
    assert 'python classifier.py drain' in script
