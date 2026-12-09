"""Isolated CPU ASR worker; no remote audio upload or arbitrary commands."""
import json
import os
from pathlib import Path
import subprocess
import sys

def main():
    root = Path(__file__).resolve().parent
    source = Path(sys.argv[1]).resolve()
    if source.parent != (root/'inbound-voice').resolve():
        raise ValueError('Unexpected input directory')
    duration = float(subprocess.check_output(['ffprobe','-v','error','-show_entries',
        'format=duration','-of','default=nw=1:nk=1',str(source)],timeout=20))
    if not 0 < duration <= 120:
        raise ValueError('Voice must be at most 120 seconds')
    from faster_whisper import WhisperModel
    model = WhisperModel(str(root/'asr-model-small'), device='cpu',compute_type='int8',cpu_threads=2)
    segments, info = model.transcribe(str(source),beam_size=5,language='zh',vad_filter=True,
        condition_on_previous_text=False)
    from opencc import OpenCC
    text = ''.join(s.text for s in segments if s.no_speech_prob < .6).strip()
    text = OpenCC('t2s').convert(text)
    print(json.dumps({'text':text},ensure_ascii=False))

if __name__ == '__main__':
    main()
